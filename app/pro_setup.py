"""Настройка версии Pro при установке на Windows (10.12.2026). Запускает установщик «Для Windows 10-11 Pro»
с правами администратора; брат сам ничего не набирает.

    python -m app.pro_setup init --data <папка данных> --pgbin <папка pgsql\\bin> --pgport 5440
        База PostgreSQL для CRM: папка базы <данные>\\pgdata, служба Windows «CRM-STO-PG» (автозапуск), пользователь
        базы «crm» со своим паролем, файл <данные>\\.env (адрес базы для CRM). Уже есть (обновление, переустановка) —
        ничего не пересоздаёт, только проверяет и запускает.
    python -m app.pro_setup move-lite --data <папка данных Pro> --pgbin … --lite <папка данных Lite> [--lite-service CRM-STO]
        Переезд из установленной CRM Lite: остановить Lite (и не запускать её сама), перенести базу (app.to_pro),
        скопировать фото, архивы, сертификат СТО (телефоны не надо подключать заново). Не вышло — Lite запускается
        снова, база Pro — пустая.

Пароли — случайные, лежат в <данные>\\pg-secret.json (и в .env); оба файла видят только SYSTEM и администраторы.
Программа PostgreSQL слушает только этот компьютер (localhost): по Wi-Fi к базе не подключиться, только к CRM.
Что делалось — в <данные>\\logs\\pro-setup.log.
"""
import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

PG_SERVICE = "CRM-STO-PG"
DB, ROLE = "crm", "crm"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOG: list[Path] = []


def say(msg: str):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line, flush=True)
    for f in LOG:
        try:
            with f.open("a", encoding="utf-8") as h:
                h.write(line + "\n")
        except OSError:
            pass


def run(cmd: list[str], check=True, env=None, timeout=600) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, env=env, timeout=timeout, creationflags=NOWIN)
    out = (r.stdout or b"").decode("utf-8", "replace") + (r.stderr or b"").decode("utf-8", "replace")
    if r.returncode != 0 and check:
        raise RuntimeError(f"{Path(cmd[0]).name} {' '.join(cmd[1:3])}: код {r.returncode}\n{out.strip()[-1500:]}")
    return r


def protect(path: Path):
    """Файл видят только SYSTEM и администраторы Windows."""
    if os.name == "nt" and not os.getenv("CRM_SETUP_NO_ACL"):   # NO_ACL — только проверка без прав администратора
        run(["icacls", str(path), "/inheritance:r", "/grant:r", "*S-1-5-18:F", "*S-1-5-32-544:F"], check=False)


def secret_file(data: Path) -> Path:
    return data / "pg-secret.json"


def read_secret(data: Path) -> dict:
    f = secret_file(data)
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def url(sec: dict, superuser=False, db=DB) -> str:
    user, pw = ("postgres", sec["super"]) if superuser else (ROLE, sec["crm"])
    return f"postgresql+psycopg://{user}:{pw}@127.0.0.1:{sec['port']}/{db}"


def write_env(data: Path, sec: dict, pgbin: Path):
    env = data / ".env"
    keep = []
    if env.exists():
        keep = [x for x in env.read_text(encoding="utf-8").splitlines()
                if x.strip() and not x.startswith(("DATABASE_URL=", "PG_BIN=", "CRM_EDITION="))]
    env.write_text("\n".join(["# 10.12.2026: CRM Pro — адрес базы PostgreSQL (пишет установщик, вручную не править)",
                              f"DATABASE_URL={url(sec)}", f"PG_BIN={pgbin}", "CRM_EDITION=pro", *keep]) + "\n",
                   encoding="utf-8")
    protect(env)


def service_state(name: str) -> str:
    """'' — службы нет; иначе RUNNING / STOPPED / START_PENDING…"""
    r = run(["sc", "query", name], check=False)
    out = (r.stdout or b"").decode("cp866", "replace")
    if r.returncode != 0 and "1060" in out:
        return ""
    for word in ("RUNNING", "STOPPED", "START_PENDING", "STOP_PENDING"):
        if word in out:
            return word
    return "UNKNOWN" if r.returncode == 0 else ""


def wait_db(sec: dict, superuser=True, seconds=90) -> bool:
    import psycopg
    end = time.time() + seconds
    while time.time() < end:
        try:
            with psycopg.connect(url(sec, superuser, "postgres").replace("+psycopg", ""), connect_timeout=3):
                return True
        except Exception:  # noqa: BLE001
            # служба базы уже остановилась сама (ошибка при запуске) — ждать дальше нечего
            if os.name == "nt" and time.time() > end - seconds + 15 and service_state(PG_SERVICE) == "STOPPED":
                return False
            time.sleep(1)
    return False


# 10.12.2026: служба базы — от встроенного пользователя Windows NetworkService (как у официального установщика
# PostgreSQL). Папка базы — только ему, Windows и администраторам; обычным пользователям компьютера её не прочитать.
PG_ACCOUNT = r"NT AUTHORITY\NetworkService"


def grant_pgdata(pgdata: Path):
    """Права — только на саму папку (наследуемые), всё внутри — «как у папки» (/reset).
    10.12.2026: первая версия ставила права с /T на каждый файл: у файла пометки (OI)(CI) не бывает, и файлы
    оставались вообще без прав — их не мог прочитать никто, даже Windows («Permission denied» у службы базы).
    /reset чинит и такие файлы (у владельца — администраторов — право менять права есть всегда). Проверено на папке."""
    if os.name == "nt" and not os.getenv("CRM_SETUP_NO_ACL"):
        run(["icacls", str(pgdata), "/inheritance:r", "/grant:r", "*S-1-5-18:(OI)(CI)F", "*S-1-5-32-544:(OI)(CI)F",
             "*S-1-5-20:(OI)(CI)F", "/Q"], check=False)
        run(["icacls", str(pgdata / "*"), "/reset", "/T", "/C", "/Q"], check=False)


def _conf(pgdata: Path, port: int):
    """Свои настройки — отдельным файлом в конце postgresql.conf (основной не трогаем)."""
    (pgdata / "crm-sto.conf").write_text(
        "# CRM СТО Pro (10.12.2026). Только этот компьютер; CRM подключается сама.\n"
        f"port = {port}\nlisten_addresses = 'localhost'\nmax_connections = 200\nshared_buffers = 256MB\n"
        "logging_collector = on\nlog_directory = 'log'\nlog_rotation_age = 7d\nlog_truncate_on_rotation = on\n"
        "log_filename = 'postgresql-%a.log'\n", encoding="utf-8")
    conf = pgdata / "postgresql.conf"
    text = conf.read_text(encoding="utf-8")
    if "include = 'crm-sto.conf'" not in text:
        conf.write_text(text + "\n# CRM СТО Pro\ninclude = 'crm-sto.conf'\n", encoding="utf-8")


def init(data: Path, pgbin: Path, port: int, no_service: bool = False) -> int:
    pgdata = data / "pgdata"
    sec = read_secret(data)
    if not (pgdata / "PG_VERSION").exists():
        say(f"Новая база PostgreSQL: {pgdata}, порт {port}")
        sec = {"super": secrets.token_urlsafe(24), "crm": secrets.token_urlsafe(24), "port": port}
        secret_file(data).write_text(json.dumps(sec), encoding="utf-8")
        protect(secret_file(data))
        pw = data / "pg-init.tmp"
        pw.write_text(sec["super"], encoding="utf-8")
        try:
            run([str(pgbin / "initdb.exe"), "-D", str(pgdata), "-U", "postgres", f"--pwfile={pw}",
                 "-A", "scram-sha-256", "-E", "UTF8", "--locale-provider=icu", "--icu-locale=ru-RU", "--locale=C"],
                env={**os.environ, "LC_ALL": "C"})
        finally:
            pw.unlink(missing_ok=True)
        _conf(pgdata, port)
    elif not sec:
        raise RuntimeError(f"Папка базы {pgdata} есть, а файла с паролем {secret_file(data)} нет — "
                           "восстановите его из копии или начните с чистой базы")
    else:
        say(f"База PostgreSQL уже есть ({pgdata}), порт {sec['port']} — не пересоздаю")
    if no_service:   # проверка на ПК разработчика (без прав администратора): база без службы Windows
        # без перехвата вывода: запущенная база унаследовала бы канал, и мы ждали бы его вечно
        subprocess.run([str(pgbin / "pg_ctl.exe"), "-D", str(pgdata), "-l", str(data / "logs" / "pg.log"), "-w", "start"],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env={**os.environ, "LC_ALL": "C"}, creationflags=NOWIN, timeout=120)
    state = "RUNNING" if no_service else service_state(PG_SERVICE)
    if not no_service:
        grant_pgdata(pgdata)
    if not state:
        say(f"Регистрирую службу {PG_SERVICE}")
        run([str(pgbin / "pg_ctl.exe"), "register", "-N", PG_SERVICE, "-D", str(pgdata), "-S", "auto", "-w",
             "-U", PG_ACCOUNT])
        run(["sc", "description", PG_SERVICE, "База PostgreSQL для CRM СТО Pro (только этот компьютер)"], check=False)
        run(["sc", "failure", PG_SERVICE, "reset=", "3600", "actions=", "restart/10000/restart/30000/restart/60000"],
            check=False)
    if not no_service:
        # 10.12.2026: первая версия регистрировала службу от LocalSystem — та с урезанными правами не читала свою папку
        run(["sc", "config", PG_SERVICE, "obj=", PG_ACCOUNT, "password=", ""], check=False)
    if not no_service and service_state(PG_SERVICE) != "RUNNING":
        say(f"Запускаю службу {PG_SERVICE}")
        run(["sc", "start", PG_SERVICE], check=False)
    if not wait_db(sec):
        raise RuntimeError(f"База PostgreSQL не отвечает (порт {sec['port']}). Журнал базы: {pgdata / 'log'}, "
                           "а также «Просмотр событий Windows → Приложение», источник PostgreSQL")
    import psycopg
    with psycopg.connect(url(sec, True, "postgres").replace("+psycopg", ""), autocommit=True) as c:
        if not c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone():
            say("Создаю пользователя базы crm")
            from psycopg import sql
            c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(ROLE), sql.Literal(sec["crm"])))
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DB,)).fetchone():
            say("Создаю базу crm")
            c.execute(f"CREATE DATABASE {DB} OWNER {ROLE}")
    write_env(data, sec, pgbin)
    say("База PostgreSQL готова")
    return 0


def _own_tables(sec: dict):
    """Перенос шёл от главного пользователя базы — все таблицы отдаём пользователю crm (CRM дописывает колонки сама)."""
    import psycopg
    with psycopg.connect(url(sec, True).replace("+psycopg", ""), autocommit=True) as c:
        for (t,) in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall():
            c.execute(f'ALTER TABLE public."{t}" OWNER TO {ROLE}')


def _reset_db(sec: dict):
    import psycopg
    with psycopg.connect(url(sec, True, "postgres").replace("+psycopg", ""), autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {DB} WITH (FORCE)")
        c.execute(f"CREATE DATABASE {DB} OWNER {ROLE}")


COPY_SKIP_FILES = {"crm.db", "crm.db-wal", "crm.db-shm", ".env", "admin-setup.json", "port.txt", "pg-secret.json"}
COPY_SKIP_DIRS = {"backups", "logs", "pgdata"}


def copy_lite_files(lite: Path, data: Path) -> int:
    """Фото, логотип, значок, архивы, сертификат СТО, ключ входа — из папки Lite в папку Pro (копия, Lite не трогаем)."""
    n = 0
    for item in lite.iterdir():
        if item.name in COPY_SKIP_FILES or item.name in COPY_SKIP_DIRS or item.name.startswith("crm.db"):
            continue
        dst = data / item.name
        if item.is_dir():
            shutil.copytree(item, dst, dirs_exist_ok=True)
            n += sum(1 for _ in item.rglob("*"))
        else:
            shutil.copy2(item, dst)
            n += 1
    return n


def _lite_free(db: Path, seconds=120) -> bool:
    from .services.dbversion import db_free
    for _ in range(seconds):
        if db_free(db):
            return True
        time.sleep(1)
    return False


def move_lite(data: Path, pgbin: Path, lite: Path, lite_service: str) -> int:
    sec = read_secret(data)
    src = lite / "crm.db"
    if not src.exists():
        say(f"Базы Lite нет ({src}) — переносить нечего")
        return 1
    had_service = bool(service_state(lite_service))
    if had_service:
        say(f"Останавливаю CRM Lite (служба {lite_service}) и выключаю её автозапуск")
        run(["sc", "config", lite_service, "start=", "demand"], check=False)
        run(["sc", "stop", lite_service], check=False)
    if not _lite_free(src):
        say("CRM Lite не остановилась за 2 минуты — перенос не сделан")
        _lite_back(lite_service, had_service)
        return 1
    from . import to_pro
    try:
        rep = to_pro.migrate(src, url(sec, superuser=True), say=lambda m: say("  " + m.strip()))
    except Exception as e:  # noqa: BLE001
        say(f"Перенос не удался: {e}")
        _reset_db(sec)
        _lite_back(lite_service, had_service)
        return 1
    txt = to_pro.report_text(rep, src, url(sec))
    report = data / f"Переезд из Lite — {datetime.now():%Y-%m-%d_%H-%M}.txt"
    report.write_text(txt, encoding="utf-8")
    say(txt)
    if not rep["ok"]:
        say("Есть расхождения — база Pro очищена, CRM Lite запущена снова")
        _reset_db(sec)
        _lite_back(lite_service, had_service)
        return 2
    _own_tables(sec)
    n = copy_lite_files(lite, data)
    say(f"Скопировано файлов (фото, архивы, сертификат СТО): {n}")
    (data / "moved-from-lite.txt").write_text(f"{datetime.now():%d.%m.%Y %H:%M}\n{lite}\n", encoding="utf-8")
    say("Переезд из Lite закончен. CRM Lite остановлена (не удалена): автозапуск выключен.")
    return 0


def _lite_back(service: str, had: bool):
    if had:
        run(["sc", "config", service, "start=", "auto"], check=False)
        run(["sc", "start", service], check=False)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["init", "move-lite"])
    ap.add_argument("--data", required=True)
    ap.add_argument("--pgbin", required=True)
    ap.add_argument("--pgport", type=int, default=5440)
    ap.add_argument("--lite", default="")
    ap.add_argument("--lite-service", default="CRM-STO")
    ap.add_argument("--no-service", action="store_true")
    a = ap.parse_args(argv)
    data, pgbin = Path(a.data), Path(a.pgbin)
    data.mkdir(parents=True, exist_ok=True)
    (data / "logs").mkdir(exist_ok=True)
    LOG.append(data / "logs" / "pro-setup.log")
    # программа CRM читает папку данных и адрес базы при загрузке — ставим до импорта app.*
    os.environ["CRM_DATA_DIR"] = str(data)
    os.environ["PG_BIN"] = str(pgbin)
    os.environ["CRM_EDITION"] = "pro"
    try:
        if a.cmd == "init":
            return init(data, pgbin, a.pgport, a.no_service)
        sec = read_secret(data)
        if not sec:
            say("Нет файла с паролем базы — сначала init")
            return 1
        os.environ["DATABASE_URL"] = url(sec)
        return move_lite(data, pgbin, Path(a.lite), a.lite_service)
    except Exception as e:  # noqa: BLE001
        say(f"ОШИБКА: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
