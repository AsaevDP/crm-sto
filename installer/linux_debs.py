"""PostgreSQL 18 для сервера (Ubuntu Server 24.04) — пакеты .deb на флешку, чтобы ставить без интернета (10.12.2026).

Что делает:
1. Читает списки пакетов Ubuntu 24.04 (noble, noble-updates, noble-security: main + universe) и PostgreSQL (apt.postgresql.org,
   noble-pgdg) из installer/tools/linux/index и список того, что уже стоит в чистой Ubuntu Server 24.04 (.manifest).
2. Считает, какие пакеты нужны для postgresql-18 и postgresql-client-18 (со всеми зависимостями, без «рекомендуемых»),
   кроме тех, что уже есть в чистой системе нужной версии.
3. Скачивает их в installer/tools/linux/debs (проверяет SHA256) и пишет там Packages — это маленький «склад пакетов»,
   из которого apt на сервере ставит PostgreSQL без интернета (deb [trusted=yes] file:… ./).

Запуск (на ПК разработчика, нужен интернет):  .venv\\Scripts\\python installer\\linux_debs.py
Индексы скачиваются заново, если их нет: --refresh — скачать заново всегда.
"""
import gzip
import hashlib
import re
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
LINUX = HERE / "tools" / "linux"
INDEX = LINUX / "index"
DEBS = LINUX / "debs"
MANIFEST = INDEX / "ubuntu-24.04.5-live-server-amd64.manifest"
UBUNTU = "http://archive.ubuntu.com/ubuntu/"
PGDG = "https://apt.postgresql.org/pub/repos/apt/"
SOURCES = [(f"ubuntu-{s}-{c}.gz", UBUNTU, f"dists/{s}/{c}/binary-amd64/Packages.gz")
           for s in ("noble", "noble-updates", "noble-security") for c in ("main", "universe")]
SOURCES.append(("pgdg-noble-main.gz", PGDG, "dists/noble-pgdg/main/binary-amd64/Packages.gz"))
WANT = ["postgresql-18", "postgresql-client-18"]
# Библиотеки базы, которые есть в списке установочной Ubuntu, но могут не попасть в саму систему (список .manifest —
# от установщика Ubuntu, а не от установленного сервера). Кладём на флешку всё равно: уже стоит — apt их не тронет.
ALSO = ["libicu74", "libxml2", "libxslt1.1", "libnuma1", "libjson-perl", "ssl-cert"]


# ---------- сравнение версий Debian (как dpkg --compare-versions) ----------
def _order(c: str) -> int:
    if c == "~":
        return -1
    if c.isdigit():
        return 0
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a: str, b: str) -> int:
    while a or b:
        na = re.match(r"^[^0-9]*", a).group(0)
        nb = re.match(r"^[^0-9]*", b).group(0)
        a, b = a[len(na):], b[len(nb):]
        for i in range(max(len(na), len(nb))):
            x = _order(na[i]) if i < len(na) else 0
            y = _order(nb[i]) if i < len(nb) else 0
            if x != y:
                return -1 if x < y else 1
        da = re.match(r"^[0-9]*", a).group(0)
        db = re.match(r"^[0-9]*", b).group(0)
        a, b = a[len(da):], b[len(db):]
        x, y = int(da or 0), int(db or 0)
        if x != y:
            return -1 if x < y else 1
    return 0


def vcmp(a: str, b: str) -> int:
    def split(v):
        ep, _, rest = v.rpartition(":") if ":" in v else ("0", "", v)
        up, _, rev = rest.rpartition("-") if "-" in rest else (rest, "", "0")
        return int(ep or 0), up, rev
    ea, ua, ra = split(a)
    eb, ub, rb = split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)


def satisfies(ver: str, op: str | None, want: str | None) -> bool:
    if not op:
        return True
    c = vcmp(ver, want)
    return {"<<": c < 0, "<=": c <= 0, "=": c == 0, ">=": c >= 0, ">>": c > 0}[op]


# ---------- списки пакетов ----------
def fetch(url: str, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".part")
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.replace(dst)


def stanzas(text: str):
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        d, key = {}, None
        for line in block.splitlines():
            if line.startswith((" ", "\t")) and key:
                d[key] += "\n" + line
            elif ":" in line:
                key, _, val = line.partition(":")
                d[key] = val.strip()
        d["_raw"] = block.strip()
        yield d


def load(refresh: bool):
    pkgs: dict[str, list[dict]] = {}
    provides: dict[str, list[dict]] = {}
    for fname, base, path in SOURCES:
        f = INDEX / fname
        if refresh or not f.exists():
            print("скачиваю", base + path)
            fetch(base + path, f)
        for st in stanzas(gzip.decompress(f.read_bytes()).decode("utf-8", "replace")):
            if st.get("Architecture") not in ("amd64", "all"):
                continue
            st["_base"] = base
            pkgs.setdefault(st["Package"], []).append(st)
            for p in parse_deps(st.get("Provides", "")):
                provides.setdefault(p[0][0], []).append(st)
    installed = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if "\t" in line:
            name, ver = line.split("\t", 1)
            installed[name.split(":")[0]] = ver.strip()
    return pkgs, provides, installed


def parse_deps(s: str):
    """'a (>= 1) | b, c' → [[(a, '>=', '1'), (b, None, None)], [(c, None, None)]]"""
    out = []
    for group in filter(None, (g.strip() for g in s.split(","))):
        alts = []
        for alt in group.split("|"):
            m = re.match(r"^\s*([^\s(:\[]+)(?::\S+)?\s*(?:\(\s*([<>=]+)\s*([^)\s]+)\s*\))?", alt)
            if m:
                alts.append((m.group(1), m.group(2), m.group(3)))
        out.append(alts)
    return out


def best(pkgs, name, op, ver):
    cands = [p for p in pkgs.get(name, []) if satisfies(p["Version"], op, ver)]
    return max(cands, key=lambda p: _key(p["Version"])) if cands else None


class _key:
    def __init__(self, v):
        self.v = v

    def __lt__(self, other):
        return vcmp(self.v, other.v) < 0


def resolve(pkgs, provides, installed):
    chosen: dict[str, dict] = {}
    queue = [[(n, None, None)] for n in WANT]
    for n in ALSO:
        pick = best(pkgs, n, None, None)
        if pick is None:
            raise SystemExit(f"Нет пакета {n}")
        chosen[n] = pick
        for field in ("Pre-Depends", "Depends"):
            queue.extend(parse_deps(pick.get(field, "")))
    while queue:
        alts = queue.pop(0)
        # уже есть в чистой системе или уже выбрано — хватит
        done = False
        for name, op, ver in alts:
            if name in chosen and satisfies(chosen[name]["Version"], op, ver):
                done = True
                break
            if name in installed and satisfies(installed[name], op, ver):
                done = True
                break
            if not op and any(p["Package"] in installed or p["Package"] in chosen for p in provides.get(name, [])):
                done = True
                break
        if done:
            continue
        pick = None
        for name, op, ver in alts:
            pick = best(pkgs, name, op, ver)
            if pick is None and not op and provides.get(name):
                pick = max(provides[name], key=lambda p: _key(p["Version"]))
            if pick:
                break
        if pick is None:
            raise SystemExit(f"Не найден пакет для зависимости: {alts}")
        if pick["Package"] in chosen:
            if vcmp(pick["Version"], chosen[pick["Package"]]["Version"]) <= 0:
                continue
        chosen[pick["Package"]] = pick
        for field in ("Pre-Depends", "Depends"):
            queue.extend(parse_deps(pick.get(field, "")))
    return chosen


def download(chosen: dict[str, dict]):
    DEBS.mkdir(parents=True, exist_ok=True)
    keep = set()
    lines = []
    for name in sorted(chosen):
        st = chosen[name]
        fn = Path(st["Filename"]).name
        keep.add(fn)
        dst = DEBS / fn
        sha = st.get("SHA256", "")
        if not dst.exists() or hashlib.sha256(dst.read_bytes()).hexdigest() != sha:
            print(f"скачиваю {fn}")
            fetch(st["_base"] + st["Filename"], dst)
        if hashlib.sha256(dst.read_bytes()).hexdigest() != sha:
            raise SystemExit(f"Не совпала контрольная сумма: {fn}")
        raw = re.sub(r"^Filename: .*$", f"Filename: ./{fn}", st["_raw"], flags=re.M)
        lines.append(raw)
    (DEBS / "Packages").write_text("\n\n".join(lines) + "\n", encoding="utf-8")
    for f in DEBS.glob("*.deb"):   # пакеты от прошлого расчёта, которые больше не нужны, — не берём в сборку
        if f.name not in keep:
            f.rename(f.with_suffix(".deb.old"))
    return keep


def main():
    pkgs, provides, installed = load("--refresh" in sys.argv)
    chosen = resolve(pkgs, provides, installed)
    keep = download(chosen)
    size = sum((DEBS / f).stat().st_size for f in keep)
    print(f"\nПакетов: {len(keep)}, {size / 1048576:.1f} МБ — {DEBS}")
    for n in sorted(chosen):
        print(f"  {n} {chosen[n]['Version']}")


if __name__ == "__main__":
    main()
