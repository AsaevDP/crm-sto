"""Копии базы PostgreSQL (09.12.2026, версия Pro).

У SQLite база — один файл, копия = снимок файла. У PostgreSQL базу держит отдельная программа-сервер, копия делается
её же инструментом pg_dump (файл .dump — сжатый, восстанавливается pg_restore). Остальная CRM об этом не знает:
backup / dbversion / copy_places сами выбирают нужный способ по DATABASE_URL.

Где искать pg_dump: переменная PG_BIN (ставит установщик Pro), папка .pg/pgsql/bin в проекте (проверка на ПК
разработчика), иначе — в PATH (сервер: пакет postgresql-client).
"""
import os
import shutil
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..config import DATABASE_URL, ROOT

SUFFIX = ".dump"


def is_pg(url: str | None = None) -> bool:
    return (url or DATABASE_URL).startswith("postgresql")


def libpq_url(url: str | None = None) -> str:
    """postgresql+psycopg://… → postgresql://… (так понимают pg_dump / psycopg)."""
    u = url or DATABASE_URL
    return "postgresql://" + u.split("://", 1)[1]


def parts(url: str | None = None) -> dict:
    s = urlsplit(libpq_url(url))
    return {"host": s.hostname or "127.0.0.1", "port": str(s.port or 5432), "user": unquote(s.username or ""),
            "password": unquote(s.password or ""), "db": s.path.lstrip("/")}


def tool(name: str) -> str:
    exe = name + (".exe" if os.name == "nt" else "")
    for d in (os.getenv("PG_BIN"), ROOT / ".pg" / "pgsql" / "bin"):
        if d and (Path(d) / exe).exists():
            return str(Path(d) / exe)
    found = shutil.which(name)
    if not found:
        raise RuntimeError(f"Не найдена программа {name} (PostgreSQL). Укажите папку в PG_BIN.")
    return found


def _env(url: str | None = None) -> dict:
    p = parts(url)
    env = dict(os.environ)
    if p["password"]:
        env["PGPASSWORD"] = p["password"]
    env["PGCLIENTENCODING"] = "UTF8"
    return env


def _args(url: str | None = None) -> list[str]:
    p = parts(url)
    a = ["-h", p["host"], "-p", p["port"]]
    if p["user"]:
        a += ["-U", p["user"]]
    return a


def _run(cmd: list[str], url: str | None = None, timeout: int = 3600):
    r = subprocess.run(cmd, env=_env(url), capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"{Path(cmd[0]).stem}: {msg[-800:]}")
    return r


def dump(dst: Path, url: str | None = None) -> Path:
    """Вся база в один файл (сжатый формат pg_dump). Пишем во временный и переименовываем — недописанной копии не будет."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    _run([tool("pg_dump"), *_args(url), "-Fc", "--no-owner", "--no-privileges", "-f", str(tmp), parts(url)["db"]], url)
    tmp.replace(dst)
    return dst


def check(path: Path) -> bool:
    """Копия читается (pg_restore видит её оглавление)."""
    try:
        r = _run([tool("pg_restore"), "--list", str(path)], timeout=600)
        return b"TABLE DATA" in r.stdout or b"TABLE" in r.stdout
    except Exception:
        return False


def restore(src: Path, url: str | None = None):
    """Вернуть базу из копии: всё в базе стирается и заливается из файла. CRM должна быть остановлена."""
    import psycopg
    with psycopg.connect(libpq_url(url), autocommit=True) as c:
        c.execute("DROP SCHEMA public CASCADE")
        c.execute("CREATE SCHEMA public")
    _run([tool("pg_restore"), *_args(url), "--no-owner", "--no-privileges", "--exit-on-error", "-d", parts(url)["db"],
          str(src)], url)


def other_connections(url: str | None = None) -> int:
    """Сколько ещё программ подключено к базе (кроме нас). Для отката: CRM должна быть остановлена."""
    import psycopg
    with psycopg.connect(libpq_url(url), autocommit=True) as c:
        return c.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                         "AND pid <> pg_backend_pid()").fetchone()[0]


def connect(url: str | None = None):
    import psycopg
    return psycopg.connect(libpq_url(url), autocommit=True)
