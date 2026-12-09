"""Установщик Pro (10.12.2026): что переносится из папки Lite и что нет; .env для CRM."""
from pathlib import Path

from app import pro_setup as ps


def test_copy_lite_files_skips_db_and_backups(tmp_path):
    lite, pro = tmp_path / "lite", tmp_path / "pro"
    for p in ("crm.db", "crm.db-wal", "port.txt", "secret.key", "tls/ca.crt", "media/logo.png",
              "photos/a/1.jpg", "archive/clients/x.json", "backups/crm-1.db", "logs/x.log"):
        f = lite / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x", encoding="utf-8")
    pro.mkdir()
    ps.copy_lite_files(lite, pro)
    got = {str(p.relative_to(pro)).replace("\\", "/") for p in pro.rglob("*") if p.is_file()}
    assert got == {"secret.key", "tls/ca.crt", "media/logo.png", "photos/a/1.jpg", "archive/clients/x.json"}


def test_write_env_keeps_other_lines(tmp_path, monkeypatch):
    monkeypatch.setenv("CRM_SETUP_NO_ACL", "1")
    (tmp_path / ".env").write_text("SECRET_KEY=abc\nDATABASE_URL=old\n", encoding="utf-8")
    ps.write_env(tmp_path, {"crm": "pw", "super": "s", "port": 5440}, Path(r"C:\x\pgsql\bin"))
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "DATABASE_URL=postgresql+psycopg://crm:pw@127.0.0.1:5440/crm" in text
    assert "SECRET_KEY=abc" in text and "DATABASE_URL=old" not in text and "CRM_EDITION=pro" in text
