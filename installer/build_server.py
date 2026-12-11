"""Сборка версии для сервера — папка «Для сервера Pro (Linux, большая СТО)» (10.12.2026).

Запуск:  .venv\\Scripts\\python installer\\build_server.py      (или installer\\build.py server)

Нужно один раз (installer/tools/linux, в git не попадает):
  cpython-3.11.18-linux-x86_64.tar.gz — Python 3.11 для Linux (github.com/astral-sh/python-build-standalone,
      «install_only»: готовый Python в одной папке, работает на любой современной Linux);
  wheels/ — библиотеки CRM для Linux тех же версий, что в .venv (pip download … --platform manylinux…, список —
      installer/requirements-server.txt);
  debs/ — PostgreSQL 18 для Ubuntu 24.04 со всем нужным (installer/linux_debs.py).

Результат: installer/out/Для сервера Pro (Linux, большая СТО)/crm-sto-server/ — копировать на флешку целиком:
  install.sh        — установка и обновление (sudo bash install.sh)
  program.tar.gz    — Python + библиотеки + CRM (распаковывается в /opt/crm-sto)
  debs/             — PostgreSQL 18 (ставится без интернета)
  crm-sto, crm-sto.service — команда управления и служба
  VERSION, README.txt, SHA256SUMS (install.sh проверяет, что с флешки всё скопировалось без ошибок)
"""
import hashlib
import io
import re
import shutil
import sys
import tarfile
import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LINUX = HERE / "tools" / "linux"
PYTAR = LINUX / "cpython-3.11.18-linux-x86_64.tar.gz"
WHEELS = LINUX / "wheels"
DEBS = LINUX / "debs"
SRC = HERE / "server"
OUTDIR = HERE / "out" / "Для сервера Pro (Linux, большая СТО)"
KIT = OUTDIR / "crm-sto-server"
SITE = "python/lib/python3.11/site-packages/"
# Python для Linux без того, что CRM не нужно (тесты Python, окна tkinter, IDLE)
SKIP_PY = re.compile(r"^python/lib/python3\.11/(test|idlelib|tkinter|turtledemo|lib2to3)/|_tkinter")


def version() -> str:
    return re.search(r'VERSION = "([^"]+)"', (ROOT / "app" / "version.py").read_text(encoding="utf-8")).group(1)


def _info(name: str, size: int, mode: int, mtime: float | None = None) -> tarfile.TarInfo:
    ti = tarfile.TarInfo(name)
    ti.size, ti.mode, ti.mtime = size, mode, int(mtime or time.time())
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = "root"
    return ti


def _mode(name: str) -> int:
    return 0o755 if name.endswith(".so") or ".so." in name or "/bin/" in name else 0o644


def check_inputs():
    for p in (PYTAR, DEBS / "Packages"):
        if not p.exists():
            sys.exit(f"Нет {p} — см. начало installer/build_server.py")
    need = [x.split("==")[0].lower().replace("-", "_") for x in
            (HERE / "requirements-server.txt").read_text(encoding="utf-8").split() if "==" in x]
    have = {re.split(r"-\d", w.name, maxsplit=1)[0].lower().replace("-", "_") for w in WHEELS.glob("*.whl")}
    miss = [n for n in need if n not in have]
    if miss:
        sys.exit(f"Нет библиотек для Linux: {miss} — pip download (см. начало build_server.py)")
    for name in ("install.sh", "crm-sto", "crm-sto.service"):
        raw = (SRC / name).read_bytes()
        if b"\r" in raw:   # bash и systemd не понимают концы строк Windows
            sys.exit(f"installer/server/{name}: концы строк Windows (CRLF) — нужны LF")
        if name != "crm-sto.service" and not raw.startswith(b"#!/bin/bash\n"):
            sys.exit(f"installer/server/{name}: первая строка должна быть #!/bin/bash")


def program_tar(dst: Path, ver: str) -> int:
    n = 0
    with tarfile.open(dst, "w:gz", compresslevel=6) as out:
        # 1) Python для Linux — как есть (с правами и ссылками), без лишнего
        with tarfile.open(PYTAR, "r:gz") as src:
            for m in src.getmembers():
                if SKIP_PY.search(m.name) or "/__pycache__/" in m.name:
                    continue
                m.uid = m.gid = 0
                m.uname = m.gname = "root"
                out.addfile(m, src.extractfile(m) if m.isfile() else None)
                n += 1
        # 2) библиотеки CRM — распаковать колёса (wheel = zip) прямо в site-packages
        for whl in sorted(WHEELS.glob("*.whl")):
            with zipfile.ZipFile(whl) as z:
                for zi in z.infolist():
                    if zi.is_dir():
                        continue
                    name = zi.filename
                    m = re.match(r"^[^/]+\.data/(purelib|platlib|scripts|headers|data)/(.+)$", name)
                    if m:
                        if m.group(1) not in ("purelib", "platlib"):
                            continue
                        name = m.group(2)
                    data = z.read(zi)
                    mt = time.mktime(zi.date_time + (0, 0, -1))
                    out.addfile(_info(SITE + name, len(data), _mode(name), mt), io.BytesIO(data))
                    n += 1
        # 3) программа CRM
        for f in sorted((ROOT / "app").rglob("*")):
            if f.is_dir() or "__pycache__" in f.parts or f.suffix in (".pyc", ".pyo"):
                continue
            rel = "app/" + f.relative_to(ROOT / "app").as_posix()
            data = f.read_bytes()
            out.addfile(_info(rel, len(data), 0o644, f.stat().st_mtime), io.BytesIO(data))
            n += 1
        for name, data in (("VERSION", ver.encode()), ("README.txt", (SRC / "README.txt").read_bytes())):
            out.addfile(_info(name, len(data), 0o644), io.BytesIO(data))
    return n


def verify(tar: Path):
    with tarfile.open(tar, "r:gz") as t:
        names = set(t.getnames())
    for need in ("python/bin/python3.11", "python/bin/python3", SITE + "fastapi/__init__.py", SITE + "psycopg/__init__.py",
                 SITE + "sqlalchemy/__init__.py", SITE + "uvicorn/__init__.py", SITE + "pydantic_core/__init__.py",
                 "app/main.py", "app/serve.py", "app/to_pro.py", "app/static/css/app.css", "VERSION"):
        if need not in names:
            sys.exit(f"В program.tar.gz нет {need}")
    if not any(n.startswith(SITE + "psycopg_binary") and n.endswith(".so") for n in names):
        sys.exit("В program.tar.gz нет psycopg_binary (*.so) — драйвер PostgreSQL для Linux")


def build() -> Path:
    ver = version()
    check_inputs()
    if KIT.exists():
        shutil.rmtree(KIT)
    (KIT / "debs").mkdir(parents=True)
    tar = KIT / "program.tar.gz"
    n = program_tar(tar, ver)
    verify(tar)
    for name in ("install.sh", "crm-sto", "crm-sto.service", "README.txt"):
        shutil.copy2(SRC / name, KIT / name)
    (KIT / "VERSION").write_text(ver, encoding="ascii", newline="\n")
    pk = (DEBS / "Packages").read_text(encoding="utf-8")
    debs = re.findall(r"^Filename: \./(\S+)$", pk, flags=re.M)
    for d in debs:
        shutil.copy2(DEBS / d, KIT / "debs" / d)
    shutil.copy2(DEBS / "Packages", KIT / "debs" / "Packages")
    # Release — «оглавление» склада пакетов: без него новые apt ругаются на склад без подписи (с trusted=yes — пускают)
    pkb = (KIT / "debs" / "Packages").read_bytes()
    from email.utils import formatdate
    (KIT / "debs" / "Release").write_text(
        "Origin: CRM-STO\nLabel: CRM-STO\nSuite: local\nCodename: local\n"
        f"Date: {formatdate(usegmt=True)}\nArchitectures: amd64 all\nSHA256:\n"
        f" {hashlib.sha256(pkb).hexdigest()} {len(pkb)} Packages\n", encoding="ascii", newline="\n")
    # контрольные суммы: install.sh проверяет, что с флешки всё скопировалось без ошибок
    lines = []
    for f in sorted(KIT.rglob("*")):
        if f.is_file() and f.name != "SHA256SUMS":
            lines.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(KIT).as_posix()}")
    (KIT / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    # 10.12.2026 (брат): две инструкции PDF рядом с папкой — «ноутбук как сервер» и «настоящий сервер»
    # 11.12.2026: берём из комплекта «Инструкции» (В5, В6 — основной экземпляр), если он собран на этом ПК
    import shutil
    import subprocess
    kit = ROOT / "Инструкции" / "6 Только владелец"
    ready = [kit / n / f"{n}.pdf" for n in ("В5 Сервер из старого ноутбука", "В6 Настоящий сервер СТО")]
    if all(p.exists() for p in ready):
        for p in ready:
            shutil.copy2(p, OUTDIR / p.name)
        print("[server] инструкции В5, В6 — из папки «Инструкции»")
    else:   # комплекта нет — по-старому, из docs/owner
        docs = [ROOT / "docs" / "owner" / n for n in ("05-server-iz-noutbuka.md", "06-nastoyashchiy-server.md")]
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "make_owner_pdf.py"), *map(str, docs), "--out", str(OUTDIR)],
                           capture_output=True, text=True, encoding="utf-8",
                           env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
        print(r.stdout.strip() or r.stderr.strip()[-500:])
    size = sum(f.stat().st_size for f in KIT.rglob("*") if f.is_file())
    print(f"[server] версия {ver}: program.tar.gz — {n} файлов, пакетов PostgreSQL {len(debs)}, всего {size / 1048576:.0f} МБ")
    print(f"[server] готово: {KIT}")
    return KIT


if __name__ == "__main__":
    build()
