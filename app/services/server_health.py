"""Здоровье сервера (10.12.2026, версия для сервера Ubuntu): «зеркало» дисков (RAID) и место на диске с данными.

Сломался или отключился один диск зеркала — CRM продолжает работать на втором, и без подсказки этого никто не заметит.
Поэтому: админу 🔴 «!» у «Настроек» и блок «Сервер: диски» в «Данные и восстановление» (что случилось и что делать).
Читает только /proc/mdstat (Linux) и свободное место — ничего не меняет. На Windows и без зеркала — пусто.
"""
import re
import shutil
from pathlib import Path

from ..config import DATA_DIR

MDSTAT = Path("/proc/mdstat")
LOW_GB = 5          # меньше 5 ГБ свободно — тревога
LOW_PART = 0.10     # или меньше 10 % диска


def parse_mdstat(text: str) -> list[dict]:
    """Массивы из /proc/mdstat: имя, вид (raid1…), диски, сколько должно быть / работает, идёт ли восстановление."""
    arrays, cur = [], None
    for line in text.splitlines():
        m = re.match(r"^(md\S*)\s*:\s*(\S+)\s+(?:\(\S+\)\s+)?(raid\d+|linear)?\s*(.*)$", line)
        if m:
            disks = re.findall(r"(\S+?)\[\d+\](\((?:F|S|W)\))?", m.group(4))
            cur = {"name": m.group(1), "active": m.group(2) == "active", "level": m.group(3) or "",
                   "disks": [d for d, flag in disks if flag != "(F)"],
                   "failed": [d for d, flag in disks if flag == "(F)"],
                   "need": 0, "have": 0, "map": "", "sync": ""}
            arrays.append(cur)
            continue
        if cur is None:
            continue
        m = re.search(r"\[(\d+)/(\d+)\]\s*\[([U_]+)\]", line)
        if m:
            cur["need"], cur["have"], cur["map"] = int(m.group(1)), int(m.group(2)), m.group(3)
        m = re.search(r"(recovery|resync|reshape|check)\s*=\s*([\d.]+%)(?:.*finish=([\d.]+min))?", line)
        if m:
            cur["sync"] = f"{m.group(1)} {m.group(2)}" + (f", осталось ≈ {m.group(3).replace('min', ' мин')}" if m.group(3) else "")
    for a in arrays:
        a["degraded"] = bool(a["need"]) and a["have"] < a["need"] or bool(a["failed"]) or not a["active"]
    return arrays


def raid() -> list[dict]:
    try:
        return parse_mdstat(MDSTAT.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return []


def disk(path: Path | None = None) -> dict:
    try:
        u = shutil.disk_usage(path or DATA_DIR)
    except OSError:
        return {}
    free_gb = u.free / 1024 ** 3
    return {"total_gb": round(u.total / 1024 ** 3, 1), "free_gb": round(free_gb, 1),
            "low": free_gb < LOW_GB or (u.total and u.free / u.total < LOW_PART)}


def alerts(arrays: list[dict] | None = None, d: dict | None = None) -> list[str]:
    """Что не так — словами (пусто — всё хорошо)."""
    arrays = raid() if arrays is None else arrays
    d = disk() if d is None else d
    out = []
    for a in arrays:
        if a["degraded"]:
            if a["sync"]:
                out.append(f"Зеркало {a['name']}: восстанавливается ({a['sync']}) — пока работает один диск")
            else:
                out.append(f"Зеркало {a['name']}: работает только {a['have']} диск из {a['need']} — "
                           "проверьте второй диск (на сервере: sudo crm-sto raid)")
    if d.get("low"):
        out.append(f"Мало места на диске с данными: свободно {d['free_gb']} ГБ из {d['total_gb']}")
    return out


def overview() -> dict:
    arrays = raid()
    d = disk()
    return {"raid": arrays, "disk": d, "alerts": alerts(arrays, d)}
