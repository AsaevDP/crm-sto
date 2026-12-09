"""Сборка установщика CRM СТО для Windows (09.12.2026).

Запуск (из папки проекта):  .venv\\Scripts\\python installer\\build.py
Нужно один раз (installer/tools, в git не попадает):
  python-3.11.9-embed-amd64.zip — python.org (Python внутри установщика, без установки на ПК СТО);
  WinSW.NET461.exe — github.com/winsw (CRM как служба Windows);
  inno/ISCC.exe — Inno Setup (собирает один файл Setup.exe).
Результат: installer/out/CRM-STO-Setup-<версия>.exe.

Что внутри (папка installer/build/CRM-STO = будущая C:\\Program Files\\CRM-STO):
  python/   — встроенный Python 3.11 + библиотеки из .venv (без тестовых: pytest, httpx…)
  app/      — программа CRM
  service/  — служба Windows (WinSW + настройки), «Откатить обновление»
  VERSION   — номер версии
"""
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "installer"
TOOLS = HERE / "tools"
BUILD = HERE / "build" / "CRM-STO"
OUT = HERE / "out"
PY_ZIP = TOOLS / "python-3.11.9-embed-amd64.zip"
WINSW = TOOLS / "WinSW.NET461.exe"
def _iscc() -> Path:
    """Inno Setup: своя папка installer/tools/inno или обычная установка («Далее, Далее, Готово»)."""
    import os
    for p in (TOOLS / "inno",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 7",
              Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 7",
              Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 7",
              Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6",
              Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6"):
        if (p / "ISCC.exe").exists():
            return p / "ISCC.exe"
    return TOOLS / "inno" / "ISCC.exe"


ISCC = _iscc()
SITE = ROOT / ".venv" / "Lib" / "site-packages"
# Только для тестов и разработки — в установщик не кладём
SKIP_PKGS = re.compile(r"^(pytest|_pytest|pluggy|iniconfig|pip|setuptools|wheel|_distutils_hack|httpx|httpcore|"
                       r"certifi|distutils-precedence\.pth|py\.py)([-_.].*)?$", re.I)


def version() -> str:
    text = (ROOT / "app" / "version.py").read_text(encoding="utf-8")
    return re.search(r'VERSION = "([^"]+)"', text).group(1)


def _ignore(_dir, names):   # чужие .pyc из .venv не берём — compileall сделает свои (precompile)
    return [n for n in names if n in ("__pycache__",) or n.endswith((".pyc", ".pyo"))]


def build_tree() -> str:
    ver = version()
    for need in (PY_ZIP, WINSW):
        if not need.exists():
            sys.exit(f"Нет файла {need} — см. начало build.py")
    if BUILD.exists():
        shutil.rmtree(BUILD)
    BUILD.mkdir(parents=True)
    # 1) Python: встроенный пакет + путь к библиотекам и к программе
    py = BUILD / "python"
    with zipfile.ZipFile(PY_ZIP) as z:
        z.extractall(py)
    pth = next(py.glob("python3*._pth"))
    pth.write_text("python311.zip\n.\nLib\\site-packages\n..\nimport site\n", encoding="utf-8")
    # 2) библиотеки из .venv (кроме тестовых)
    dst = py / "Lib" / "site-packages"
    dst.mkdir(parents=True)
    for item in SITE.iterdir():
        if SKIP_PKGS.match(item.name) or item.name == "__pycache__":
            continue
        if item.is_dir():
            shutil.copytree(item, dst / item.name, ignore=_ignore)
        else:
            shutil.copy2(item, dst / item.name)
    # 3) программа
    shutil.copytree(ROOT / "app", BUILD / "app", ignore=_ignore)
    (BUILD / "VERSION").write_text(ver, encoding="utf-8")
    # 4) служба и «Откатить обновление»
    svc = BUILD / "service"
    svc.mkdir()
    shutil.copy2(WINSW, svc / "CRM-STO-service.exe")
    xml = (HERE / "service" / "CRM-STO-service.xml").read_text(encoding="utf-8")
    if not xml.isascii() or "__PORT__" not in xml:   # установщик правит файл как простой текст — только латиница
        sys.exit("CRM-STO-service.xml: только латиница и метка __PORT__")
    (svc / "CRM-STO-service.xml").write_text(xml, encoding="ascii")
    # 09.12.2026: .bat — только латиница и концы строк CRLF, иначе cmd.exe читает файл кусками (первая версия сломалась)
    bat = (HERE / "service" / "rollback.bat").read_text(encoding="utf-8")
    if not bat.isascii():
        sys.exit("rollback.bat: только латиница — русский текст в app/rollback.py")
    (svc / "rollback.bat").write_bytes(bat.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))
    sys.path.insert(0, str(HERE))
    import make_icon
    make_icon.make(svc / "crm.ico")   # значок ярлыков «СТО»
    return ver


def precompile() -> None:
    """09.12.2026: первый запуск после установки шёл ~35 с — Python переводил все файлы CRM в быстрый вид (.pyc).
    Делаем это при сборке (тем же встроенным Python), запуск — за несколько секунд."""
    py = BUILD / "python" / "python.exe"
    subprocess.run([str(py), "-m", "compileall", "-q", "-j", "0", "app", "python\\Lib\\site-packages"],
                   cwd=BUILD, check=True)


def smoke() -> None:
    """Проверка сборки: встроенный Python видит библиотеки и программу (импорт app.main)."""
    py = BUILD / "python" / "python.exe"
    r = subprocess.run([str(py), "-c", "import fastapi, uvicorn, sqlalchemy, openpyxl, app.version as v; print(v.VERSION)"],
                       cwd=BUILD, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("Встроенный Python не запускает CRM:\n" + r.stderr[-2000:])
    print("Проверка сборки: версия", r.stdout.strip())


def compile_setup(ver: str) -> Path:
    if not ISCC.exists():
        sys.exit("Нет Inno Setup — установите installer/tools/innosetup-7.1.1-x64.exe (Далее → Далее → Готово)")
    OUT.mkdir(exist_ok=True)
    subprocess.run([str(ISCC), f"/DAppVer={ver}", f"/DBuildDir={BUILD}", str(HERE / "crm-sto.iss")], check=True, cwd=HERE)
    return OUT / f"CRM-STO-Setup-{ver}.exe"


if __name__ == "__main__":
    v = build_tree()
    precompile()
    smoke()
    if "--no-setup" in sys.argv:
        print("Папка программы собрана:", BUILD)
    else:
        print("Готово:", compile_setup(v))
