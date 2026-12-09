"""Подключение к БД и базовый класс таблиц."""
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, TypeDecorator, Uuid, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column, sessionmaker

from .config import DATABASE_URL

_SQLITE = DATABASE_URL.startswith("sqlite")
engine = create_engine(
    DATABASE_URL,
    # timeout: занятая база — ждём до 15 с, а не падаем через 5 (отчёт тестировщика 11.11.2026)
    connect_args={"check_same_thread": False, "timeout": 15} if _SQLITE else {},
    # 09.12.2026 (версия Pro, PostgreSQL): до 30 одновременных соединений, разорванное соединение — переподключиться
    **({} if _SQLITE else {"pool_size": 10, "max_overflow": 20, "pool_pre_ping": True, "pool_recycle": 1800}),
)


from sqlalchemy import String  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402


@compiles(String, "postgresql")
def _pg_varchar(type_, compiler, **kw):
    """09.12.2026 (версия Pro): SQLite длину строки не проверяет, и за год в базе накопились значения длиннее, чем
    String(10) в программе (действие журнала «view_as_stop» и т. п.). PostgreSQL такое не пустил бы — ни в работе,
    ни при переезде. Поэтому в PostgreSQL текстовые поля без ограничения длины (как в SQLite; по скорости то же самое)."""
    return "VARCHAR"


def _lower(s):
    """lower() для любых букв: встроенный в SQLite понимает только латиницу, и «тест» не находил «Тест»."""
    return s.lower() if isinstance(s, str) else s


if DATABASE_URL.startswith("sqlite"):
    # В SQLite проверка внешних ключей по умолчанию выключена — включаем.
    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")  # чтобы чтение не блокировалось записью
        cur.close()
        # Подменяем lower(): ilike в SQLAlchemy = lower(a) LIKE lower(b) → поиск без учёта регистра и по-русски
        dbapi_conn.create_function("lower", 1, _lower, deterministic=True)

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

# Кто сейчас работает и в каком филиале — заполняется при каждом запросе.
# Нужно, чтобы автоматически проставлять created_by / branch_id и писать журнал.
current_user_id: ContextVar[uuid.UUID | None] = ContextVar("current_user_id", default=None)
current_branch_id: ContextVar[uuid.UUID | None] = ContextVar("current_branch_id", default=None)
# Админ работает «глазами сотрудника» — его id попадает в журнал рядом с именем сотрудника (12.11.2026)
acting_admin_id: ContextVar[uuid.UUID | None] = ContextVar("acting_admin_id", default=None)


_last_now = datetime.min.replace(tzinfo=timezone.utc)
_now_lock = __import__("threading").Lock()


def now() -> datetime:
    """Текущее время UTC, каждый вызов — строго позже предыдущего (09.12.2026, версия Pro).
    На Windows часы Python идут шагами ~15 мс: у двух работ, созданных подряд, было одинаковое created_at.
    SQLite при равенстве отдаёт строки в порядке добавления, PostgreSQL — как придётся (мойщик начинал не ту услугу).
    Теперь порядок по created_at = порядок создания."""
    global _last_now
    from datetime import timedelta
    with _now_lock:
        t = datetime.now(timezone.utc)
        if t <= _last_now:
            t = _last_now + timedelta(microseconds=1)
        _last_now = t
        return t


class UTCDateTime(TypeDecorator):
    """Дата-время всегда в UTC и всегда «с поясом».
    SQLite не хранит часовой пояс и отдаёт время без него — тогда .astimezone() в шаблонах считал UTC местным
    временем, и все часы на экранах были на 2 часа раньше (исправлено 10.11.2026). Тут: пишем в UTC,
    читаем — помечаем как UTC. В PostgreSQL (шаг 8) пояс хранится и так."""
    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if isinstance(value, datetime):
            value = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            value = value.astimezone(timezone.utc)
            if dialect.name == "sqlite":
                value = value.replace(tzinfo=None)  # в SQLite храним как раньше: UTC без пояса
        return value

    def process_result_value(self, value, dialect):
        if isinstance(value, datetime) and value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value


class Base(DeclarativeBase):
    pass


class Entity(Base):
    """Общие поля всех таблиц: id UUID, branch_id, created_at, updated_at, created_by."""
    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=now, onupdate=now)

    @declared_attr
    def branch_id(cls) -> Mapped[uuid.UUID]:
        return mapped_column(Uuid, ForeignKey("branches.id"), index=True)

    @declared_attr
    def created_by(cls) -> Mapped[uuid.UUID | None]:
        return mapped_column(Uuid, ForeignKey("users.id", use_alter=True), nullable=True)


def add_missing_columns():
    """До Alembic (шаг 8): если в модели появилась новая колонка, а таблица уже есть —
    добавляем колонку, не трогая данные. Удаление/переименование так не делается."""
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have:
                    ddl = col.type.compile(dialect=engine.dialect)
                    sd = getattr(col.server_default, "arg", None)   # 12.11.2026: старые строки получают значение по умолчанию
                    if isinstance(sd, str):
                        ddl += " DEFAULT '" + sd.replace("'", "''") + "'"
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}'))


def ensure_unique_indexes():
    """Уникальные метки форм: даже два одновременных нажатия не создадут два платежа / два наряда.
    (ALTER TABLE ADD COLUMN не умеет UNIQUE — индекс создаём отдельно; пустые значения не мешают.)"""
    from sqlalchemy import text
    with engine.begin() as conn:
        conn.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS ux_payments_form_token ON payments (form_token)'))
        conn.execute(text('CREATE UNIQUE INDEX IF NOT EXISTS ux_work_orders_intake_token ON work_orders (intake_token)'))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
