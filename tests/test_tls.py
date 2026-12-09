"""Шифрование (09.12.2026): свой сертификат СТО — корневой + сертификат компьютера, без сторонних библиотек.
Проверяем настоящим TLS-соединением: клиент, которому дали только корневой сертификат, доверяет серверу по
localhost и 127.0.0.1; сменились адреса — сертификат компьютера новый, корневой тот же."""
import socket
import ssl
import threading

from app.services import tls


def _handshake(paths, host: str) -> dict:
    srv = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv.load_cert_chain(str(paths["cert"]), str(paths["key"]))
    cli = ssl.create_default_context(cafile=str(paths["ca"]))
    lsock = socket.socket()
    lsock.bind(("127.0.0.1", 0))
    lsock.listen(1)
    port = lsock.getsockname()[1]
    err = []

    def serve():
        conn, _ = lsock.accept()
        try:
            with srv.wrap_socket(conn, server_side=True) as s:
                s.recv(10)
        except Exception as e:   # noqa: BLE001
            err.append(e)

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    with socket.create_connection(("127.0.0.1", port)) as raw:
        with cli.wrap_socket(raw, server_hostname=host) as s:
            cert = s.getpeercert()
            s.send(b"ping")
    t.join(5)
    lsock.close()
    return cert


def test_certificates_work(tmp_path, monkeypatch):
    monkeypatch.setattr(tls, "folder", lambda: tmp_path / "tls")
    monkeypatch.setattr(tls, "_sto_name", lambda: "Мотор")
    monkeypatch.setattr(tls, "local_ips", lambda: ["192.168.1.55"])
    p = tls.ensure()
    assert p["changed"]
    for host in ("localhost", "127.0.0.1"):
        cert = _handshake(p, host)
        alt = cert["subjectAltName"]
        assert ("IP Address", "192.168.1.55") in alt and ("DNS", "localhost") in alt
    # файлы для телефонов
    assert (tmp_path / "tls" / "ca.der").stat().st_size > 500
    assert b"com.apple.security.root" in (tmp_path / "tls" / "sto.mobileconfig").read_bytes()
    # повторный запуск — ничего не меняется
    ca_before = p["ca"].read_bytes()
    assert not tls.ensure()["changed"]
    # сменился адрес в Wi-Fi — новый сертификат компьютера, корневой тот же (телефоны ничего не переставляют)
    monkeypatch.setattr(tls, "local_ips", lambda: ["192.168.0.20"])
    assert tls.needs_renew()
    p2 = tls.ensure()
    assert p2["changed"] and p2["ca"].read_bytes() == ca_before
    assert ("IP Address", "192.168.0.20") in _handshake(p2, "localhost")["subjectAltName"]


def test_wrong_ca_is_rejected(tmp_path, monkeypatch):
    """Чужая СТО (другой корневой) — соединению не доверяют."""
    monkeypatch.setattr(tls, "_sto_name", lambda: "А")
    monkeypatch.setattr(tls, "local_ips", lambda: [])
    monkeypatch.setattr(tls, "folder", lambda: tmp_path / "a")
    a = tls.ensure()
    monkeypatch.setattr(tls, "folder", lambda: tmp_path / "b")
    b = tls.ensure()
    try:
        _handshake({"cert": a["cert"], "key": a["key"], "ca": b["ca"]}, "localhost")
        raise AssertionError("чужому сертификату поверили")
    except ssl.SSLCertVerificationError:
        pass
