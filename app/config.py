"""Настройки запуска. Берутся из переменных окружения или файла .env в корне."""
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("CRM_DATA_DIR") or ROOT / "data")  # тесты подменяют на временную папку
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_dotenv():
    """Простейшее чтение .env (без лишних зависимостей). 09.12.2026: и из папки данных — у установленной CRM
    программа заменяется при обновлении, а настройки (порт и т. п.) лежат рядом с базой."""
    for env in (DATA_DIR / ".env", ROOT / ".env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()
# 09.12.2026 (брат): у боевой установки ВСЁ, что накопилось (база, фото, логотип, копии, архивы), — в папке данных
# (C:\ProgramData\CRM-STO), а программа (C:\Program Files\CRM-STO) при обновлении заменяется целиком.
_PROD_ENV = os.getenv("CRM_PROD") == "1"
MEDIA_DIR = Path(os.getenv("CRM_MEDIA_DIR") or (DATA_DIR / "media" if _PROD_ENV else ROOT / "media"))
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

# На шаге 8 здесь будет postgresql+psycopg://...
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{(DATA_DIR / 'crm.db').as_posix()}")


def _secret_key() -> str:
    """Ключ подписи сессий. Генерируется один раз и хранится в data/secret.key."""
    if os.getenv("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    f = DATA_DIR / "secret.key"
    if not f.exists():
        f.write_text(secrets.token_hex(32), encoding="utf-8")
    return f.read_text(encoding="utf-8").strip()


SECRET_KEY = _secret_key()
PORT = int(os.getenv("PORT", "8810"))

# Демо-режим (публичный показ на хостинге, напр. Render):
# - у тестовых сотрудников пароль из DEMO_PASSWORD (не из открытого репозитория);
# - вход по PIN и картам выключен (их значения есть в открытом коде);
# - сверху плашка «Демо-версия».
DEMO = os.getenv("DEMO") == "1"
DEMO_PASSWORD = os.getenv("DEMO_PASSWORD", "")
if DEMO and len(DEMO_PASSWORD) < 8:
    raise RuntimeError("В демо-режиме нужна переменная DEMO_PASSWORD (от 8 символов)")
# 09.12.2026 (брат): боевой режим — установка на СТО (ставит установщик). Пустая база: никаких тестовых сотрудников,
# только админ без пароля → страница «Первый запуск» (пароль, название СТО, страна). Сотрудников заводит админ.
PROD = os.getenv("CRM_PROD") == "1"
if PROD and DEMO:
    raise RuntimeError("CRM_PROD и DEMO вместе нельзя")
# Cookie только по HTTPS (на хостинге и на шаге 8)
# 10.12.2026: версия Pro (PostgreSQL) ставится отдельной программой рядом с Lite — свои ярлыки «CRM СТО Pro» и служба
PRO = os.getenv("CRM_EDITION") == "pro" or DATABASE_URL.startswith("postgresql")
if os.getenv("CRM_EDITION") == "pro" and not DATABASE_URL.startswith("postgresql"):
    # 10.12.2026: установка Pro не доделана (нет .env с адресом базы) — не запускаемся молча на пустой SQLite
    raise RuntimeError(f"CRM Pro: не найден адрес базы PostgreSQL (файл {DATA_DIR / '.env'}). "
                       "Запустите установщик CRM СТО Pro ещё раз.")
APP_TITLE = "CRM СТО Pro" if os.getenv("CRM_EDITION") == "pro" else "CRM СТО"   # группа «Пуск», ярлыки
SERVICE_ID = os.getenv("CRM_SERVICE_ID", "CRM-STO-Pro" if os.getenv("CRM_EDITION") == "pro" else "CRM-STO")
# 10.12.2026 (брат): версия для сервера (Ubuntu Server 24.04, «Для сервера Pro») — ставит installer/server/install.sh.
# Это та же Pro, только службы — systemd, команда `crm-sto` вместо ярлыков «Пуска», на экранах — подсказки для сервера.
SERVER = os.getenv("CRM_SERVER") == "1"
COOKIE_SECURE =os.getenv("COOKIE_SECURE") == "1" or os.getenv("CRM_HTTPS") == "1"   # 09.12.2026: и у версии с шифрованием
HTTPS = os.getenv("CRM_HTTPS") == "1"
