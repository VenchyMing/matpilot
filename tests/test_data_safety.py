"""Migration, recoverability and hostile archive regression tests."""

import io
import json
import sqlite3
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from matpilot import backups, migrations, services, store
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as result:
        yield result


def test_upgrade_retains_data_and_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    store._initialize_v1()
    with store.connection() as db:
        db.execute("INSERT INTO projects VALUES ('p','kept','test','today')")
    store.initialize()
    assert store.projects()[0]["id"] == "p"
    snapshots = list((tmp_path / "migration-backups").glob("*.sqlite3"))
    assert len(snapshots) == 1
    with sqlite3.connect(snapshots[0]) as db:
        assert (
            db.execute(
                "SELECT value FROM settings WHERE key='schema_version'"
            ).fetchone()[0]
            == "1"
        )
        assert db.execute("SELECT name FROM projects").fetchone()[0] == "kept"
    store.initialize()
    assert len(list((tmp_path / "migration-backups").glob("*.sqlite3"))) == 1


def test_future_schema_rejected_without_modification(client):
    with store.connection() as db:
        db.execute("UPDATE settings SET value='999' WHERE key='schema_version'")
    with pytest.raises(ValueError, match="Unsupported"):
        store.initialize()
    with store.connection() as db:
        assert (
            db.execute(
                "SELECT value FROM settings WHERE key='schema_version'"
            ).fetchone()[0]
            == "999"
        )


def test_trash_restore_and_confirmed_purge(client):
    services.seed_demo()
    item = store.list_materials()["items"][0]
    result = services.run_xrd(item["id"])
    client.delete("/api/materials/" + item["id"])
    assert store.list_materials()["total"] == 8
    assert client.get("/api/materials/" + item["id"]).status_code == 404
    assert client.get("/api/trash").json()[0]["id"] == item["id"]
    assert (
        client.post(
            f"/api/trash/{item['id']}/purge", json={"confirmation": "bad"}
        ).status_code
        == 400
    )
    assert client.post(f"/api/trash/{item['id']}/restore").status_code == 200
    assert store.list_materials()["total"] == 9
    client.delete("/api/materials/" + item["id"])
    assert (
        client.post(
            f"/api/trash/{item['id']}/purge", json={"confirmation": item["id"]}
        ).status_code
        == 200
    )
    assert store.analysis(result["analysis_id"])["parameters"]["structure"]


def test_backup_roundtrip_new_directory(client):
    services.seed_demo()
    payload = client.get("/api/backup").content
    assert backups.inspect(payload)["counts"]["materials"] == 9
    restored = backups.restore(payload)
    assert not restored["active_database_changed"]
    assert Path(restored["directory"]) != store.data_dir()
    with sqlite3.connect(Path(restored["directory"]) / "materials.sqlite3") as db:
        assert db.execute("SELECT count(*) FROM materials").fetchone()[0] == 9
    assert store.list_materials()["total"] == 9


@pytest.mark.parametrize(
    "bad", ["../escape", "originals/../../escape", "C:/escape", "originals\\escape"]
)
def test_reject_path_traversal(client, bad):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(bad, "no")
    with pytest.raises(ValueError, match="非法"):
        backups.inspect(output.getvalue())


def test_reject_corruption(client):
    source = backups.create()
    output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(source)) as original, zipfile.ZipFile(
        output, "w"
    ) as archive:
        for name in original.namelist():
            archive.writestr(
                name,
                b"corrupted" if name == "materials.sqlite3" else original.read(name),
            )
    with pytest.raises(ValueError, match="校验失败"):
        backups.inspect(output.getvalue())
