"""Шифрование (HTTPS) — свой сертификат СТО (09.12.2026, брат: «версия с шифрованием»).

Как устроено (просто): на компьютере СТО CRM сама делает две «печати»:
- **корневой сертификат СТО** (ca.crt) — один раз, на 10 лет. Его один раз ставят на телефоны и другие компьютеры —
  после этого они доверяют CRM этой СТО. У каждой СТО он свой (создаётся при установке, ключ никуда не уходит).
- **сертификат компьютера** (server.crt) — на адреса этого компьютера в Wi-Fi (и localhost), на 397 дней
  (дольше iPhone не принимает). Подписан корневым. Сменился адрес / скоро кончится срок — CRM делает новый сама,
  на телефонах ничего переставлять не нужно (они доверяют корневому).

Без сторонних библиотек: ключи RSA-2048 и сертификаты X.509 собираем сами (Python-библиотека cryptography на
Windows 7 не работает). Python умеет большие числа быстро — ключ делается за несколько секунд.
Файлы — <папка данных>/tls: ca.key, ca.crt, server.key, server.crt, ca.der (для Android), sto.mobileconfig (iPhone).
"""
import base64
import hashlib
import ipaddress
import json
import secrets
import socket
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..config import DATA_DIR

CA_DAYS = 3650
LEAF_DAYS = 397
RENEW_BEFORE = 30


def folder() -> Path:
    return DATA_DIR / "tls"


# ---------------------------------------------------------------- DER (ASN.1)
def _len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + _len(len(body)) + body


def _int(n: int) -> bytes:
    b = n.to_bytes(max(1, (n.bit_length() + 8) // 8), "big")   # +8: старший бит 0 (число положительное)
    return _tlv(0x02, b)


def _seq(*items: bytes) -> bytes:
    return _tlv(0x30, b"".join(items))


def _set(*items: bytes) -> bytes:
    return _tlv(0x31, b"".join(items))


def _oid(dotted: str) -> bytes:
    p = [int(x) for x in dotted.split(".")]
    out = bytes([40 * p[0] + p[1]])
    for v in p[2:]:
        chunk = [v & 0x7F]
        v >>= 7
        while v:
            chunk.append(0x80 | (v & 0x7F))
            v >>= 7
        out += bytes(reversed(chunk))
    return _tlv(0x06, out)


def _utf8(s: str) -> bytes:
    return _tlv(0x0C, s.encode("utf-8"))


def _bits(b: bytes) -> bytes:
    return _tlv(0x03, b"\x00" + b)


def _flags(byte: int) -> bytes:
    """keyUsage: BIT STRING, в начале — сколько младших битов не используется (строгий DER, iPhone проверяет)."""
    unused = (byte & -byte).bit_length() - 1 if byte else 0
    return _tlv(0x03, bytes([unused, byte]))


def _octets(b: bytes) -> bytes:
    return _tlv(0x04, b)


def _bool(v: bool) -> bytes:
    return _tlv(0x01, b"\xff" if v else b"\x00")


def _time(t: datetime) -> bytes:
    t = t.astimezone(timezone.utc)
    if t.year < 2050:
        return _tlv(0x17, t.strftime("%y%m%d%H%M%SZ").encode())
    return _tlv(0x18, t.strftime("%Y%m%d%H%M%SZ").encode())


def _explicit(n: int, body: bytes) -> bytes:
    return _tlv(0xA0 + n, body)


# ---------------------------------------------------------------- RSA
def _is_prime(n: int, rounds: int = 40) -> bool:
    if n < 2:
        return False
    for p in (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37):
        if n % p == 0:
            return n == p
    d, r = n - 1, 0
    while d % 2 == 0:
        d //= 2
        r += 1
    for _ in range(rounds):
        a = secrets.randbelow(n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int) -> int:
    while True:
        c = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if _is_prime(c):
            return c


def new_key(bits: int = 2048) -> dict:
    e = 65537
    while True:
        p, q = _prime(bits // 2), _prime(bits // 2)
        if p == q:
            continue
        phi = (p - 1) * (q - 1)
        try:
            d = pow(e, -1, phi)
        except ValueError:
            continue
        n = p * q
        if n.bit_length() == bits:
            return {"n": n, "e": e, "d": d, "p": p, "q": q}


def _key_der(k: dict) -> bytes:
    """PKCS#1 RSAPrivateKey."""
    return _seq(_int(0), _int(k["n"]), _int(k["e"]), _int(k["d"]), _int(k["p"]), _int(k["q"]),
                _int(k["d"] % (k["p"] - 1)), _int(k["d"] % (k["q"] - 1)), _int(pow(k["q"], -1, k["p"])))


def _pub_der(k: dict) -> bytes:
    """SubjectPublicKeyInfo."""
    return _seq(_seq(_oid("1.2.840.113549.1.1.1"), b"\x05\x00"), _bits(_seq(_int(k["n"]), _int(k["e"]))))


def _sign(k: dict, data: bytes) -> bytes:
    """RSASSA-PKCS1-v1_5 + SHA-256."""
    digest_info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(data).digest()
    size = (k["n"].bit_length() + 7) // 8
    em = b"\x00\x01" + b"\xff" * (size - len(digest_info) - 3) + b"\x00" + digest_info
    return pow(int.from_bytes(em, "big"), k["d"], k["n"]).to_bytes(size, "big")


def _parse_key(der: bytes) -> dict:
    """Обратно из PKCS#1 (наш же формат): последовательность целых."""
    def read(buf, i):
        tag = buf[i]
        ln = buf[i + 1]
        i += 2
        if ln & 0x80:
            nb = ln & 0x7F
            ln = int.from_bytes(buf[i:i + nb], "big")
            i += nb
        return tag, buf[i:i + ln], i + ln
    _, body, _ = read(der, 0)
    vals, i = [], 0
    while i < len(body):
        _, v, i = read(body, i)
        vals.append(int.from_bytes(v, "big"))
    return {"n": vals[1], "e": vals[2], "d": vals[3], "p": vals[4], "q": vals[5]}


# ---------------------------------------------------------------- сертификаты
SIG_ALG = _seq(_oid("1.2.840.113549.1.1.11"), b"\x05\x00")   # sha256WithRSAEncryption


def _name(cn: str, org: str) -> bytes:
    return _seq(_set(_seq(_oid("2.5.4.10"), _utf8(org))), _set(_seq(_oid("2.5.4.3"), _utf8(cn))))


def _ski(k: dict) -> bytes:
    return hashlib.sha1(_seq(_int(k["n"]), _int(k["e"]))).digest()


def _ext(oid: str, critical: bool, value: bytes) -> bytes:
    return _seq(_oid(oid), *([_bool(True)] if critical else []), _octets(value))


def _cert(subject: bytes, issuer: bytes, pub: dict, signer: dict, days: int, exts: list[bytes]) -> bytes:
    now = datetime.now(timezone.utc) - timedelta(days=1)   # на день раньше — если часы на телефоне чуть отстают
    tbs = _seq(_explicit(0, _int(2)), _int(secrets.randbits(63) | 1), SIG_ALG, issuer,
               _seq(_time(now), _time(now + timedelta(days=days))), subject, _pub_der(pub),
               _explicit(3, _seq(*exts)))
    return _seq(tbs, SIG_ALG, _bits(_sign(signer, tbs)))


def _pem(kind: str, der: bytes) -> str:
    b = base64.b64encode(der).decode()
    return f"-----BEGIN {kind}-----\n" + "\n".join(b[i:i + 64] for i in range(0, len(b), 64)) + f"\n-----END {kind}-----\n"


def _unpem(text: str) -> bytes:
    return base64.b64decode("".join(x for x in text.splitlines() if x and not x.startswith("-----")))


def local_ips() -> list[str]:
    """Адреса этого компьютера в сетях (без VPN и служебных) — на них выписывается сертификат компьютера."""
    ips = set()
    try:
        ips |= {a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        pass
    try:   # основной адрес (наружу ничего не отправляется — UDP без пакетов)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    out = []
    for ip in ips:
        a = ipaddress.ip_address(ip)
        if a.is_private and not a.is_loopback and not a.is_link_local:
            out.append(ip)
    return sorted(out)


def _sto_name() -> str:
    try:
        from sqlalchemy import select
        from ..db import SessionLocal
        from ..models import Branch
        from . import settings as st
        with SessionLocal() as db:
            bid = db.scalar(select(Branch.id))
            return (st.get(db, bid, "branding").get("name") or "СТО") if bid else "СТО"
    except Exception:
        return "СТО"


def _make_ca(name: str):
    k = new_key()
    subj = _name(f"CRM {name} — корневой сертификат", f"CRM {name}")
    ski = _ski(k)
    exts = [_ext("2.5.29.19", True, _seq(_bool(True))),                            # basicConstraints CA
            _ext("2.5.29.15", True, _flags(0x06)),                          # keyCertSign, cRLSign
            _ext("2.5.29.14", False, _octets(ski))]
    return k, _cert(subj, subj, k, k, CA_DAYS, exts)


def _make_leaf(ca_key: dict, ca_der: bytes, name: str, ips: list[str]):
    k = new_key()
    host = socket.gethostname()
    alt = [_tlv(0x82, b"localhost"), _tlv(0x87, bytes([127, 0, 0, 1]))]
    if host and host.isascii():
        alt.append(_tlv(0x82, host.encode()))
    alt += [_tlv(0x87, ipaddress.ip_address(ip).packed) for ip in ips]
    exts = [_ext("2.5.29.19", True, _seq()),                                        # не CA
            _ext("2.5.29.15", True, _flags(0xA0)),                          # digitalSignature, keyEncipherment
            _ext("2.5.29.37", False, _seq(_oid("1.3.6.1.5.5.7.3.1"))),              # serverAuth
            _ext("2.5.29.17", False, _seq(*alt)),                                   # адреса
            _ext("2.5.29.14", False, _octets(_ski(k))),
            _ext("2.5.29.35", False, _seq(_tlv(0x80, _ski(ca_key))))]               # кем подписан
    issuer = _ca_subject(ca_der)
    subj = _name(f"CRM {name} — {ips[0] if ips else 'localhost'}", f"CRM {name}")
    return k, _cert(subj, issuer, k, ca_key, LEAF_DAYS, exts)


def _ca_subject(ca_der: bytes) -> bytes:
    """Subject из нашего же корневого сертификата (чтобы issuer совпал байт в байт)."""
    def read(buf, i):
        tag = buf[i]
        ln = buf[i + 1]
        j = i + 2
        if ln & 0x80:
            nb = ln & 0x7F
            ln = int.from_bytes(buf[j:j + nb], "big")
            j += nb
        return buf[i:j + ln], buf[j:j + ln], j + ln
    _, cert_body, _ = read(ca_der, 0)
    _, tbs_body, _ = read(cert_body, 0)
    i, parts = 0, []
    while i < len(tbs_body):
        whole, _, i = read(tbs_body, i)
        parts.append(whole)
    return parts[5]   # version, serial, sigAlg, issuer, validity, subject


def _meta() -> dict:
    f = folder() / "meta.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def ensure() -> dict:
    """Корневой (если нет) и сертификат компьютера (если нет / сменились адреса / скоро кончится срок).
    Возвращает {"cert", "key", "ca", "changed", "ips"}."""
    d = folder()
    d.mkdir(parents=True, exist_ok=True)
    name = _sto_name()
    ca_key_f, ca_f = d / "ca.key", d / "ca.crt"
    if not (ca_key_f.exists() and ca_f.exists()):
        k, der = _make_ca(name)
        ca_key_f.write_text(_pem("RSA PRIVATE KEY", _key_der(k)), encoding="ascii")
        ca_f.write_text(_pem("CERTIFICATE", der), encoding="ascii")
        (d / "ca.der").write_bytes(der)
        (d / "sto.mobileconfig").write_bytes(mobileconfig(der, name))
    ca_key = _parse_key(_unpem(ca_key_f.read_text(encoding="ascii")))
    ca_der = _unpem(ca_f.read_text(encoding="ascii"))
    ips = local_ips()
    meta = _meta()
    srv_f, srv_key_f = d / "server.crt", d / "server.key"
    until = meta.get("until")
    stale = (not until) or datetime.fromisoformat(until) - timedelta(days=RENEW_BEFORE) < datetime.now(timezone.utc)
    changed = False
    if not (srv_f.exists() and srv_key_f.exists()) or meta.get("ips") != ips or stale:
        k, der = _make_leaf(ca_key, ca_der, name, ips)
        srv_key_f.write_text(_pem("RSA PRIVATE KEY", _key_der(k)), encoding="ascii")
        srv_f.write_text(_pem("CERTIFICATE", der) + _pem("CERTIFICATE", ca_der), encoding="ascii")   # + цепочка
        (d / "meta.json").write_text(json.dumps({
            "ips": ips, "until": (datetime.now(timezone.utc) + timedelta(days=LEAF_DAYS - 1)).isoformat(),
            "made": datetime.now(timezone.utc).isoformat()}, ensure_ascii=False), encoding="utf-8")
        changed = True
    return {"cert": srv_f, "key": srv_key_f, "ca": ca_f, "changed": changed, "ips": ips}


def needs_renew() -> bool:
    """Сменились адреса компьютера или скоро кончится срок (проверяет работающая CRM)."""
    meta = _meta()
    until = meta.get("until")
    if not until:
        return False
    return meta.get("ips") != local_ips() or \
        datetime.fromisoformat(until) - timedelta(days=RENEW_BEFORE) < datetime.now(timezone.utc)


def mobileconfig(ca_der: bytes, name: str) -> bytes:
    """Профиль для iPhone / iPad: «Настройки → Профиль загружен → Установить», потом включить доверие."""
    from xml.sax.saxutils import escape
    b64 = base64.b64encode(ca_der).decode()
    pid, cid = str(uuid.uuid4()).upper(), str(uuid.uuid4()).upper()
    title = escape(f"CRM {name}")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>PayloadContent</key><array><dict>
<key>PayloadCertificateFileName</key><string>crm-sto.cer</string>
<key>PayloadContent</key><data>{b64}</data>
<key>PayloadDisplayName</key><string>{title} — сертификат</string>
<key>PayloadIdentifier</key><string>sto.crm.ca.{cid}</string>
<key>PayloadType</key><string>com.apple.security.root</string>
<key>PayloadUUID</key><string>{cid}</string>
<key>PayloadVersion</key><integer>1</integer>
</dict></array>
<key>PayloadDescription</key><string>Чтобы телефон доверял CRM вашей СТО (шифрование)</string>
<key>PayloadDisplayName</key><string>{title}</string>
<key>PayloadIdentifier</key><string>sto.crm.{pid}</string>
<key>PayloadRemovalDisallowed</key><false/>
<key>PayloadType</key><string>Configuration</string>
<key>PayloadUUID</key><string>{pid}</string>
<key>PayloadVersion</key><integer>1</integer>
</dict></plist>
""".encode("utf-8")
