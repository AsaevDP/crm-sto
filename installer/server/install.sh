#!/bin/bash
# CRM СТО Pro — установка и обновление на сервере (Ubuntu Server 24.04, 64 бита). 10.12.2026.
#
# Запуск (с флешки или из любой папки):   sudo bash install.sh
# Новая установка: PostgreSQL 18 (с флешки, без интернета), база «crm», служба «crm-sto», шифрование (https),
#   брандмауэр, админ CRM. Данные — /srv/crm-sto и /srv/postgresql (на «зеркале» дисков, если оно смонтировано в /srv).
# Обновление (CRM уже стоит): прежняя программа откладывается в /opt/crm-sto-prev (для «crm-sto rollback»),
#   копию базы «перед обновлением» CRM делает сама при первом запуске новой версии. Логины, пароли, данные — не меняются.
# Что делалось — /var/log/crm-sto-install.log.

set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="$(cat "$HERE/VERSION" 2>/dev/null || echo '?')"
PROG=/opt/crm-sto
PREV=/opt/crm-sto-prev
DATA=/srv/crm-sto
PGROOT=/srv/postgresql
PGVER=18
CLUSTER=crm
PGPORT=5440
SVC_USER=crm-sto
LOG=/var/log/crm-sto-install.log

# ---------------------------------------------------------------- вывод
if [ -t 1 ]; then B=$'\e[1m'; R=$'\e[31m'; G=$'\e[32m'; Y=$'\e[33m'; N=$'\e[0m'; else B=; R=; G=; Y=; N=; fi
log()  { echo "$(date '+%F %T')  $*" >> "$LOG"; }
say()  { echo "  $*"; log "$*"; }
ok()   { echo "  ${G}✓${N} $*"; log "OK $*"; }
warn() { echo "  ${Y}!${N} $*"; log "WARN $*"; }
die()  { echo; echo "  ${R}ОШИБКА:${N} $*"; echo "  Подробно: $LOG"; log "ERROR $*"; exit 1; }
run()  { log "\$ $*"; "$@" >> "$LOG" 2>&1; }
ask_yes() {   # ask_yes "Вопрос" [y|n по умолчанию]
    local def="${2:-n}" a
    while true; do
        if [ "$def" = y ]; then read -r -p "  $1 [Д/н]: " a; a="${a:-д}"; else read -r -p "  $1 [д/Н]: " a; a="${a:-н}"; fi
        # «l» и «т» — те же клавиши, что «д» и «н», на английской раскладке
        case "${a,,}" in д|да|Д|ДА|Да|y|yes|l) return 0 ;; н|нет|Н|НЕТ|Нет|n|no|т|Т) return 1 ;; esac
    done
}

# ---------------------------------------------------------------- 0. проверки
if [ "$(id -u)" != 0 ]; then
    echo "Run as administrator:  sudo bash $0"
    echo "Запустите от имени администратора:  sudo bash $0"
    exit 1
fi
touch "$LOG" && chmod 600 "$LOG"
log "=== CRM СТО Pro $VERSION, запуск install.sh из $HERE"

# Русские буквы на экране сервера (без этого вместо букв — ромбики). По SSH это не нужно, но и не мешает.
if [ -f /etc/default/console-setup ] && ! grep -q '^CODESET="Uni2"' /etc/default/console-setup; then
    sed -i 's/^CODESET=.*/CODESET="Uni2"/; s/^FONTFACE=.*/FONTFACE="Fixed"/' /etc/default/console-setup
    case "$(tty 2>/dev/null)" in /dev/tty[0-9]*) setupcon --force >/dev/null 2>&1 || true ;; esac
fi

echo
echo "  ${B}CRM СТО Pro — сервер, версия $VERSION${N}"
echo "  ----------------------------------------"

. /etc/os-release 2>/dev/null
[ "${ID:-}" = ubuntu ] && [ "${VERSION_ID:-}" = "24.04" ] || die "Нужна Ubuntu Server 24.04 (сейчас: ${PRETTY_NAME:-неизвестно})"
[ "$(uname -m)" = x86_64 ] || die "Нужен 64-разрядный процессор (x86_64), сейчас: $(uname -m)"
for f in program.tar.gz debs/Packages crm-sto crm-sto.service; do
    [ -e "$HERE/$f" ] || die "Нет файла $HERE/$f — скопируйте папку crm-sto-server целиком"
done
command -v systemctl >/dev/null || die "Нет systemd — это не обычная Ubuntu Server"
if [ -f "$HERE/SHA256SUMS" ]; then
    say "Проверяю файлы с флешки…"
    (cd "$HERE" && sha256sum --quiet -c SHA256SUMS) >> "$LOG" 2>&1 \
        || die "Файлы повреждены или скопированы не полностью — скопируйте папку crm-sto-server на флешку заново"
fi

MODE=new
[ -f "$PROG/VERSION" ] && MODE=update
OLDVER="$(cat "$PROG/VERSION" 2>/dev/null || true)"

# место: программа ~250 МБ, база растёт годами
FREE_GB=$(df -BG --output=avail /srv 2>/dev/null | tail -1 | tr -dc 0-9)
[ -n "$FREE_GB" ] && [ "$FREE_GB" -lt 3 ] && die "На диске с данными (/srv) свободно меньше 3 ГБ"

# ---------------------------------------------------------------- 1. вопросы (только новая установка)
PORT=8810
ADMIN_NAME= ; ADMIN_LOGIN= ; ADMIN_PW=
if [ "$MODE" = update ]; then
    say "CRM уже установлена (версия ${OLDVER:-?}) — ${B}обновление до $VERSION${N}."
    say "Данные, логины и пароли не меняются. Прежняя программа останется для отката (sudo crm-sto rollback)."
    ask_yes "Обновить?" y || { say "Отменено. Ничего не изменено."; exit 1; }
    PORT=$(grep -E '^PORT=' "$DATA/.env" 2>/dev/null | cut -d= -f2); PORT=${PORT:-8810}
else
    echo
    if findmnt -n /srv >/dev/null 2>&1; then
        SRC=$(findmnt -n -o SOURCE /srv)
        case "$SRC" in
            /dev/md*) ok "Данные будут на «зеркале» дисков ($SRC, папка /srv)" ;;
            *) warn "Данные — на отдельном разделе $SRC (папка /srv), «зеркала» (RAID) нет" ;;
        esac
    else
        warn "Отдельного диска / «зеркала» для данных нет — данные будут на системном диске (/srv)."
        warn "Для проверки на ноутбуке это нормально. Для настоящего сервера — см. инструкцию, раздел «Зеркало дисков»."
    fi
    echo
    while true; do
        read -r -p "  Адрес CRM — порт [8810]: " p; p="${p:-8810}"
        if ! [[ "$p" =~ ^[0-9]+$ ]] || [ "$p" -lt 1024 ] || [ "$p" -gt 65535 ]; then echo "  Порт — число от 1024 до 65535"; continue; fi
        if ss -Hltn "sport = :$p" 2>/dev/null | grep -q .; then echo "  Порт $p занят другой программой — введите другой"; continue; fi
        PORT=$p; break
    done
fi

# Данные прошлой установки (программы нет, а база / папка данных есть)
KEEP_OLD=yes
if [ "$MODE" = new ] && { [ -d "$DATA" ] && [ -n "$(ls -A "$DATA" 2>/dev/null)" ] || pg_lsclusters 2>/dev/null | grep -q "^$PGVER  *$CLUSTER "; }; then
    echo
    warn "Найдены данные прошлой установки CRM ($DATA)."
    if ask_yes "Продолжить с ними (все наряды, клиенты, сотрудники останутся)? Нет — начать с чистой базы" y; then
        KEEP_OLD=yes
    else
        KEEP_OLD=no
    fi
fi

if [ "$MODE" = new ] && { [ "$KEEP_OLD" = no ] || [ ! -f "$DATA/.env" ]; }; then
    echo
    say "${B}Админ CRM (владелец)${N} — полный доступ ко всему. Пароль нигде не хранится в открытом виде."
    while true; do read -r -p "  Имя и фамилия: " ADMIN_NAME; [ -n "$ADMIN_NAME" ] && break; done
    while true; do
        read -r -p "  Логин (латиница, цифры, . _ -, от 3 знаков) [admin]: " ADMIN_LOGIN; ADMIN_LOGIN="${ADMIN_LOGIN:-admin}"
        ADMIN_LOGIN="${ADMIN_LOGIN,,}"
        [[ "$ADMIN_LOGIN" =~ ^[a-z0-9._-]{3,30}$ ]] && break || echo "  Только латиница, цифры, точка, _ и -, от 3 до 30 знаков"
    done
    while true; do
        read -r -s -p "  Пароль (от 8 знаков, при наборе не виден): " ADMIN_PW; echo
        read -r -s -p "  Пароль ещё раз: " p2; echo
        [ "${#ADMIN_PW}" -ge 8 ] || { echo "  Пароль — не короче 8 знаков"; continue; }
        [ "$ADMIN_PW" = "$p2" ] || { echo "  Пароли не совпадают"; continue; }
        [ "${ADMIN_PW,,}" != "$ADMIN_LOGIN" ] || { echo "  Пароль не должен совпадать с логином"; continue; }
        case "${ADMIN_PW,,}" in admin123|12345678|password|qwerty123|123456789|11111111) echo "  Слишком простой пароль"; continue ;; esac
        break
    done
fi
echo

# ---------------------------------------------------------------- 2. PostgreSQL 18 с флешки (без интернета)
if [ "$MODE" = update ]; then
    say "Останавливаю CRM на время обновления…"
    systemctl stop crm-sto >/dev/null 2>&1
fi
say "Ставлю базу PostgreSQL $PGVER…"
mkdir -p /etc/postgresql-common
# своя база «crm» на /srv; стандартную «main» не создавать
if [ ! -f /etc/postgresql-common/createcluster.conf ]; then
    echo "create_main_cluster = false" > /etc/postgresql-common/createcluster.conf
fi
REPO=/var/cache/crm-sto/debs
rm -rf "$REPO" && mkdir -p "$REPO" && cp "$HERE"/debs/*.deb "$HERE/debs/Packages" "$HERE/debs/Release" "$REPO"/ \
    || die "Не скопировались пакеты с флешки"
chmod 755 /var/cache/crm-sto "$REPO"; chmod 644 "$REPO"/*
APTD=$(mktemp -d /tmp/crm-apt.XXXXXX); mkdir -p "$APTD/lists/partial"
echo "deb [trusted=yes] file:$REPO ./" > "$APTD/crm.list"
APT_OPTS=(-o Dir::Etc::SourceList="$APTD/crm.list" -o Dir::Etc::SourceParts=/nonexistent -o Dir::State::Lists="$APTD/lists"
          -o APT::Sandbox::User=root -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)
run apt-get "${APT_OPTS[@]}" update || die "apt не прочитал пакеты с флешки"
DEBIAN_FRONTEND=noninteractive run apt-get "${APT_OPTS[@]}" install -y --no-install-recommends \
    "postgresql-$PGVER" "postgresql-client-$PGVER" || die "Не установился PostgreSQL (каких-то пакетов не хватает — см. журнал)"
rm -rf "$APTD"
PGBIN=/usr/lib/postgresql/$PGVER/bin
[ -x "$PGBIN/pg_dump" ] || die "Нет $PGBIN/pg_dump после установки"
ok "PostgreSQL $($PGBIN/postgres --version | awk '{print $3}')"

# ---------------------------------------------------------------- 3. пользователь CRM, папки
if ! id "$SVC_USER" >/dev/null 2>&1; then
    run useradd --system --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$SVC_USER" || die "Не создан пользователь $SVC_USER"
fi
if [ "$KEEP_OLD" = no ]; then
    STAMP=$(date +%Y%m%d-%H%M)
    say "Прежние данные откладываю (не удаляю): $DATA-old-$STAMP"
    systemctl stop crm-sto >/dev/null 2>&1
    if pg_lsclusters 2>/dev/null | grep -q "^$PGVER  *$CLUSTER "; then
        mkdir -p "$DATA/backups"
        runuser -u postgres -- "$PGBIN/pg_dump" -p "$PGPORT" -Fc -f "/tmp/crm-old-$STAMP.dump" crm >> "$LOG" 2>&1 \
            && mv "/tmp/crm-old-$STAMP.dump" "$DATA/backups/crm-перед-чистой-установкой-$STAMP.dump"
        run pg_ctlcluster "$PGVER" "$CLUSTER" stop
        run pg_dropcluster "$PGVER" "$CLUSTER"   # папку базы pg_dropcluster удаляет — копия выше уже лежит в данных
    fi
    [ -d "$DATA" ] && mv "$DATA" "$DATA-old-$STAMP"
fi
mkdir -p "$DATA" "$PGROOT"
chown "$SVC_USER:$SVC_USER" "$DATA"; chmod 750 "$DATA"
chown postgres:postgres "$PGROOT"; chmod 700 "$PGROOT"

# ---------------------------------------------------------------- 4. база crm
if ! pg_lsclusters 2>/dev/null | grep -q "^$PGVER  *$CLUSTER "; then
    say "Создаю базу (папка $PGROOT/$PGVER-$CLUSTER, порт $PGPORT, только этот сервер)"
    LANG=C.UTF-8 LC_ALL=C.UTF-8 run pg_createcluster "$PGVER" "$CLUSTER" -d "$PGROOT/$PGVER-$CLUSTER" -p "$PGPORT" \
        --start-conf=auto -- -E UTF8 --locale-provider=icu --icu-locale=ru-RU --locale=C.UTF-8 \
        || die "Не создалась база PostgreSQL"
fi
CONF=/etc/postgresql/$PGVER/$CLUSTER/conf.d
mkdir -p "$CONF"
MEM_MB=$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)
SB=$(( MEM_MB / 4 )); [ "$SB" -gt 4096 ] && SB=4096; [ "$SB" -lt 128 ] && SB=128
cat > "$CONF/crm-sto.conf" <<EOF
# CRM СТО Pro (10.12.2026). База слушает только этот сервер — снаружи к ней не подключиться, только к CRM.
listen_addresses = 'localhost'
port = $PGPORT
max_connections = 200
shared_buffers = ${SB}MB
EOF
run systemctl enable "postgresql@$PGVER-$CLUSTER"
run systemctl restart "postgresql@$PGVER-$CLUSTER" || die "База не запустилась (journalctl -u postgresql@$PGVER-$CLUSTER)"
for i in $(seq 60); do "$PGBIN/pg_isready" -q -h /var/run/postgresql -p "$PGPORT" && break; sleep 1; done
"$PGBIN/pg_isready" -q -h /var/run/postgresql -p "$PGPORT" || die "База не отвечает (порт $PGPORT)"

psql_su() { runuser -u postgres -- "$PGBIN/psql" -h /var/run/postgresql -p "$PGPORT" -v ON_ERROR_STOP=1 -qAt "$@"; }
PW=$(grep -E '^DATABASE_URL=' "$DATA/.env" 2>/dev/null | sed -E 's#^.*://crm:([^@]*)@.*#\1#')
[ -n "$PW" ] || PW=$(openssl rand -hex 24)
if [ "$(psql_su -d postgres -c "SELECT 1 FROM pg_roles WHERE rolname='crm'")" != 1 ]; then
    psql_su -d postgres -c "CREATE ROLE crm LOGIN PASSWORD '$PW'" >> "$LOG" 2>&1 || die "Не создан пользователь базы"
else
    psql_su -d postgres -c "ALTER ROLE crm LOGIN PASSWORD '$PW'" >> "$LOG" 2>&1 || die "Не обновлён пароль базы"
fi
if [ "$(psql_su -d postgres -c "SELECT 1 FROM pg_database WHERE datname='crm'")" != 1 ]; then
    psql_su -d postgres -c "CREATE DATABASE crm OWNER crm" >> "$LOG" 2>&1 || die "Не создана база crm"
fi
ok "База crm готова"

# ---------------------------------------------------------------- 5. настройки CRM (.env)
ENVF="$DATA/.env"
KEEP=""
[ -f "$ENVF" ] && KEEP=$(grep -vE '^(DATABASE_URL|PG_BIN|CRM_EDITION|CRM_SERVER|CRM_PROD|CRM_HTTPS|PORT)=' "$ENVF" | grep -v '^#' | grep . || true)
{
    echo "# CRM СТО Pro — сервер (пишет install.sh, вручную не править)"
    echo "DATABASE_URL=postgresql+psycopg://crm:$PW@127.0.0.1:$PGPORT/crm"
    echo "PG_BIN=$PGBIN"
    echo "CRM_EDITION=pro"
    echo "CRM_SERVER=1"
    echo "CRM_PROD=1"
    echo "CRM_HTTPS=1"
    echo "PORT=$PORT"
    [ -n "$KEEP" ] && echo "$KEEP"
} > "$ENVF"
chown "$SVC_USER:$SVC_USER" "$ENVF"; chmod 600 "$ENVF"
if [ -n "$ADMIN_LOGIN" ]; then
    # Админ из установщика: CRM при запуске превращает пароль в «отпечаток», а файл удаляет (routes/setup.py)
    ADMIN_NAME="$ADMIN_NAME" ADMIN_LOGIN="$ADMIN_LOGIN" ADMIN_PW="$ADMIN_PW" python3 - "$DATA/admin-setup.json" <<'PY' \
        || die "Не записан админ"
import json, os, sys
with open(sys.argv[1], "w", encoding="utf-8") as f:
    json.dump({"name": os.environ["ADMIN_NAME"], "login": os.environ["ADMIN_LOGIN"], "password": os.environ["ADMIN_PW"]}, f,
              ensure_ascii=False)
PY
    chown "$SVC_USER:$SVC_USER" "$DATA/admin-setup.json"; chmod 600 "$DATA/admin-setup.json"
    ADMIN_PW=""
fi

# ---------------------------------------------------------------- 6. программа
say "Распаковываю программу…"
rm -rf "$PROG.new" && mkdir -p "$PROG.new"
tar -xzf "$HERE/program.tar.gz" -C "$PROG.new" >> "$LOG" 2>&1 || die "Не распаковалась программа (program.tar.gz повреждён?)"
"$PROG.new/python/bin/python3" -c "import fastapi, sqlalchemy, psycopg, uvicorn" >> "$LOG" 2>&1 \
    || die "Программа не запускается на этом сервере (см. журнал)"
run "$PROG.new/python/bin/python3" -m compileall -q -j 0 "$PROG.new/app" "$PROG.new/python/lib/python3.11/site-packages"
chown -R root:root "$PROG.new"; chmod -R go-w "$PROG.new"
systemctl stop crm-sto >/dev/null 2>&1
for i in $(seq 60); do systemctl is-active -q crm-sto || break; sleep 1; done
if [ -d "$PROG" ]; then
    rm -rf "$PREV"; mv "$PROG" "$PREV"
fi
mv "$PROG.new" "$PROG"
install -m 755 "$HERE/crm-sto" /usr/local/bin/crm-sto
install -m 644 "$HERE/crm-sto.service" /etc/systemd/system/crm-sto.service
mkdir -p "$DATA/logs"; chown "$SVC_USER:$SVC_USER" "$DATA/logs"
ok "Программа $VERSION — $PROG"

# ---------------------------------------------------------------- 7. служба и брандмауэр
run systemctl daemon-reload
run systemctl enable crm-sto
run systemctl restart crm-sto || die "Служба crm-sto не запустилась (sudo crm-sto logs)"
say "Жду, пока CRM запустится (первый раз — до 2 минут)…"
UP=no
for i in $(seq 120); do
    if curl -sk -o /dev/null --max-time 3 "https://127.0.0.1:$PORT/login"; then UP=yes; break; fi
    systemctl is-failed -q crm-sto && break
    sleep 1
done
[ "$UP" = yes ] || die "CRM не отвечает. Посмотрите: sudo crm-sto logs"
ok "CRM работает"

if command -v ufw >/dev/null; then
    run ufw allow OpenSSH
    run ufw allow "$PORT/tcp"
    if ! ufw status | grep -q "Status: active"; then run ufw --force enable; fi
    ok "Брандмауэр: открыт порт $PORT (CRM) и SSH, остальное закрыто"
fi

# ---------------------------------------------------------------- готово
IPS=$(ip -4 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | grep -E '^(10|192\.168|172\.(1[6-9]|2[0-9]|3[01]))\.' || true)
echo
echo "  ${G}${B}Готово.${N} CRM СТО Pro $VERSION работает на этом сервере."
echo
if [ -n "$IPS" ]; then
    echo "  Откройте на компьютере или телефоне в сети СТО:"
    for ip in $IPS; do echo "     ${B}https://$ip:$PORT${N}"; done
else
    warn "Сервер не подключён к сети СТО (нет адреса) — проверьте кабель / Wi-Fi: ip a"
fi
echo
echo "  При первом открытии браузер предупредит «Подключение не защищено» — это нормально:"
echo "  «Дополнительно» → «Перейти на сайт». Потом «Настройки → Подключить телефон или компьютер»."
[ -n "$ADMIN_LOGIN" ] && echo "  Вход: логин ${B}$ADMIN_LOGIN${N} и пароль, который вы задали."
echo
echo "  Управление сервером:  ${B}sudo crm-sto${N}  (состояние, адреса, копии, обновление, откат…)"
[ "$MODE" = update ] && echo "  Если с новой версией что-то не так:  ${B}sudo crm-sto rollback${N}"
echo
log "=== готово ($MODE, $VERSION, порт $PORT)"
exit 0
