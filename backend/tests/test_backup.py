"""Backup and export (AMY-63): restore itself is tested in amy-common and Tasks."""

import io
import tarfile
import zipfile

from tests.conftest import AUTH


def test_backup_and_export(client):
    client.post("/api/workbooks", headers=AUTH, json={"title": "Budget"})
    for path in ("/api/backup", "/api/export"):
        assert client.get(path).status_code == 401

    r = client.get("/api/backup", headers=AUTH)
    assert r.status_code == 200, r.text
    names = tarfile.open(fileobj=io.BytesIO(r.content)).getnames()
    assert "data/sheets.db" in names

    r = client.get("/api/export", headers=AUTH)
    assert r.status_code == 200, r.text
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    for expected in ["workbooks/Budget.xlsx", "database/workbooks.json"]:
        assert expected in names, sorted(names)
    assert not any(n.startswith("secrets") for n in names)
