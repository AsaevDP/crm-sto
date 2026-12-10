"""Версия для сервера (10.12.2026, брат): Ubuntu Server 24.04, «Для сервера Pro».
- «Сервер: диски»: «зеркало» (RAID) из /proc/mdstat — всё хорошо / один диск отключён / восстанавливается / мало места;
  админу «!» у «Настроек», блок в «Данные и восстановление»;
- «Сделать копию базы сейчас» (перед переездом на сервер);
- «Места для копий» на Linux: пустая папка /mnt/… без диска — недоступна (копия не ляжет на системный диск);
- файлы установщика сервера: концы строк LF, первая строка bash, все команды crm-sto на месте.
"""
from pathlib import Path

import app.config as config
from app.services import backup
from app.services import copy_places as cp
from app.services import server_health as sh

from .test_step6 import _as

GOOD = """Personalities : [raid1] [linear] [multipath] [raid0] [raid6] [raid5] [raid4] [raid10]
md0 : active raid1 sdb1[1] sda3[0]
      487253824 blocks super 1.2 [2/2] [UU]
      bitmap: 1/4 pages [4KB], 65536KB chunk

unused devices: <none>
"""
DEGRADED = """Personalities : [raid1]
md0 : active raid1 sda3[0]
      487253824 blocks super 1.2 [2/1] [U_]
      bitmap: 2/4 pages [8KB], 65536KB chunk

unused devices: <none>
"""
FAILED = """Personalities : [raid1]
md0 : active raid1 sdb1[1](F) sda3[0]
      487253824 blocks super 1.2 [2/1] [U_]

unused devices: <none>
"""
RECOVERY = """Personalities : [raid1]
md0 : active raid1 sdb1[2] sda3[0]
      487253824 blocks super 1.2 [2/1] [U_]
      [===>.................]  recovery = 17.3% (84319232/487253824) finish=33.1min speed=202816K/sec
      bitmap: 2/4 pages [8KB], 65536KB chunk

unused devices: <none>
"""
ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "installer" / "server"


def test_mdstat_good():
    a = sh.parse_mdstat(GOOD)
    assert len(a) == 1 and a[0]["name"] == "md0" and a[0]["level"] == "raid1"
    assert a[0]["disks"] == ["sdb1", "sda3"] and (a[0]["need"], a[0]["have"]) == (2, 2)
    assert not a[0]["degraded"]
    assert sh.alerts(a, {"free_gb": 300, "total_gb": 465, "low": False}) == []


def test_mdstat_degraded_failed_recovery():
    d = sh.parse_mdstat(DEGRADED)[0]
    assert d["degraded"] and d["have"] == 1 and d["map"] == "U_"
    msg = sh.alerts([d], {})
    assert len(msg) == 1 and "работает только 1 диск из 2" in msg[0]
    f = sh.parse_mdstat(FAILED)[0]
    assert f["degraded"] and f["failed"] == ["sdb1"] and f["disks"] == ["sda3"]
    r = sh.parse_mdstat(RECOVERY)[0]
    assert r["degraded"] and r["sync"].startswith("recovery 17.3%") and "33.1 мин" in r["sync"]
    assert "восстанавливается" in sh.alerts([r], {})[0]
    assert sh.parse_mdstat("Personalities : \nunused devices: <none>\n") == []


def test_low_disk_alert():
    assert "Мало места" in sh.alerts([], {"free_gb": 2.5, "total_gb": 465, "low": True})[0]


def test_data_page_server_block_and_badge(client, monkeypatch):
    monkeypatch.setattr(config, "SERVER", True)
    monkeypatch.setattr(sh, "MDSTAT", ROOT / "data" / "_no_such_mdstat")
    _as(client, "admin")
    r = client.get("/settings/data")
    assert r.status_code == 200 and 'id="server"' in r.text and "Сервер: диски" in r.text
    assert "«Зеркала» дисков (RAID) на этом сервере нет" in r.text
    # один диск зеркала отключён — красный блок и «!» у «Настроек»
    monkeypatch.setattr(sh, "raid", lambda: sh.parse_mdstat(DEGRADED))
    r = client.get("/settings/data")
    assert "rim-red" in r.text and "работает только 1 диск из 2" in r.text
    j = client.get("/api/notify").json()
    assert "сервер: диски" in str(j.get("badges", j))
    # на Windows (не сервер) блока нет
    monkeypatch.setattr(config, "SERVER", False)
    assert 'id="server"' not in client.get("/settings/data").text


def test_db_copy_now(client):
    _as(client, "admin")
    before = {p.name for p in backup.folder().glob("crm-*")} if backup.folder().exists() else set()
    r = client.post("/settings/data/db-now", follow_redirects=False)
    assert r.status_code == 303
    new = {p.name for p in backup.folder().glob("crm-*")} - before
    assert any(n.endswith("-manual.db") for n in new)
    # не админ — нельзя
    _as(client, "irina")
    assert client.post("/settings/data/db-now", follow_redirects=False).status_code in (303, 403)
    assert {p.name for p in backup.folder().glob("crm-*-manual.db")} == {n for n in new if n.endswith("-manual.db")}


def test_copy_place_mount_check():
    # Windows: буква диска — проверки нет
    assert cp._mounted(Path("E:/Копии")) is True
    # Linux: /mnt/… на том же диске, что «/», — диск не подключён
    dev = {"/": 1, "/mnt": 1, "/mnt/crm-copy-1": 1}
    st = lambda p: type("S", (), {"st_dev": dev[p]})()   # noqa: E731
    ex = lambda p: p in dev                                # noqa: E731
    assert cp._mounted_posix("/mnt/crm-copy-1", st, ex) is False
    assert cp._mounted_posix("/mnt/crm-copy-1/СТО/копии", st, ex) is False   # папки внутри ещё нет
    dev["/mnt/crm-copy-1"] = 7   # подключён второй диск
    assert cp._mounted_posix("/mnt/crm-copy-1", st, ex) is True
    assert cp._mounted_posix("/mnt/crm-copy-1/СТО/копии", st, ex) is True
    assert cp._mounted_posix("/srv/copies", st, ex) is True   # не /mnt и не /media — как раньше


def test_server_files():
    for name in ("install.sh", "crm-sto", "crm-sto.service", "README.txt"):
        raw = (SERVER / name).read_bytes()
        assert b"\r" not in raw, f"{name}: концы строк Windows"
        assert not raw.startswith(b"\xef\xbb\xbf"), f"{name}: BOM"
    assert (SERVER / "install.sh").read_bytes().startswith(b"#!/bin/bash\n")
    cmd = (SERVER / "crm-sto").read_text(encoding="utf-8")
    for c in ("status", "address", "restart", "logs", "backup)", "restore)", "rollback)", "reset-admin)", "move)",
              "raid)", "backup-disk)", "laptop)", "battery-check)"):
        assert c in cmd, c
    unit = (SERVER / "crm-sto.service").read_text(encoding="utf-8")
    assert "EnvironmentFile=/srv/crm-sto/.env" in unit and "User=crm-sto" in unit and "Restart=always" in unit
    inst = (SERVER / "install.sh").read_text(encoding="utf-8")
    for need in ("CRM_SERVER=1", "CRM_HTTPS=1", "CRM_PROD=1", "CRM_EDITION=pro", "admin-setup.json", "sha256sum",
                 "postgresql-$PGVER", "ufw allow"):
        assert need in inst, need
    # python-модули, которые зовёт crm-sto, существуют
    for mod in ("restore_db", "rollback", "reset_admin", "to_pro"):
        assert (ROOT / "app" / f"{mod}.py").exists()
