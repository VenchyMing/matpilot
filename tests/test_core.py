"""End-to-end API, scientific result and persistence regression checks."""

import asyncio
import io
import json
import sqlite3
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

from matpilot import science, services, store, migrations
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    monkeypatch.delenv("MP_API_KEY", raising=False)
    with TestClient(app, headers={"X-MatPilot": "1"}) as result:
        yield result


@pytest.fixture
def silicon(client):
    assert client.post("/api/demo").status_code == 200
    return client.get("/api/materials?query=Si").json()["items"][0]


def test_empty_database(client):
    assert client.get("/api/health").json()["status"] == "ok"
    assert client.get("/api/materials").json() == {"items": [], "total": 0}


def test_demo_idempotent(client):
    assert client.post("/api/demo").json()["created"] == 9
    assert client.post("/api/demo").json()["created"] == 0
    assert client.get("/api/materials").json()["total"] == 9


def test_silicon_density_symmetry(client, silicon):
    result = client.get("/api/materials/" + silicon["id"]).json()
    assert result["density"] == pytest.approx(2.329, abs=0.005)
    assert result["summary"]["spacegroup_number"] == 227
    assert result["band_gap"] is None


def test_exact_element_filter(client, silicon):
    assert client.get("/api/materials?element=S").json()["total"] == 0
    assert client.get("/api/materials?element=Si").json()["total"] == 1


@pytest.mark.parametrize("fmt", ["cif", "poscar"])
def test_structure_roundtrip(client, silicon, fmt):
    response = client.get(f"/api/materials/{silicon['id']}/export?fmt={fmt}")
    assert response.status_code == 200
    parsed = science.parse_structure(response.content, "sample", fmt)
    assert parsed["summary"]["volume"] == pytest.approx(silicon["volume"], abs=1e-4)
    assert parsed["summary"]["nsites"] == silicon["nsites"]


@pytest.mark.parametrize("fmt", ["xyz", "lammps-data"])
def test_ase_export(client, silicon, fmt):
    response = client.get(f"/api/materials/{silicon['id']}/export?fmt={fmt}")
    assert response.status_code == 200
    assert len(response.text) > 100


def test_import_provenance(client, silicon):
    content = client.get(f"/api/materials/{silicon['id']}/export?fmt=cif").content
    preview = client.post(
        "/api/import-preview", files={"file": ("silicon.cif", content)}
    )
    assert preview.json()["summary"]["formula"] == "Si"
    imported = client.post(
        "/api/import",
        files={"file": ("silicon.cif", content)},
        data={"name": "Imported Si", "tags": "test, imported"},
    ).json()
    assert (
        store.data_dir() / "originals" / imported["source_hash"]
    ).read_bytes() == content
    assert imported["name"] == "Imported Si"


def test_invalid_structure_error(client):
    response = client.post(
        "/api/import-preview", files={"file": ("bad.cif", b"bad input")}
    )
    assert response.status_code == 400
    assert "解析失败" in response.json()["detail"]


def test_xrd_silicon_peak(client, silicon):
    result = client.post("/api/xrd", json={"material_id": silicon["id"]}).json()
    assert result["peaks"][0]["two_theta"] == pytest.approx(28.44, abs=0.1)
    assert max(p["intensity"] for p in result["peaks"]) == 100
    saved = client.get("/api/analyses/" + result["analysis_id"]).json()
    assert saved["parameters"]["structure"]
    assert saved["result"]["peaks"] == result["peaks"]


def test_xrd_invalid_range(client, silicon):
    assert (
        client.post(
            "/api/xrd", json={"material_id": silicon["id"], "low": 90, "high": 10}
        ).status_code
        == 400
    )


def test_supercell_invariants(client, silicon):
    result = client.post(
        "/api/transform",
        json={"material_id": silicon["id"], "factors": [2, 2, 2], "save": True},
    ).json()
    assert result["summary"]["nsites"] == 64
    assert result["summary"]["volume"] == pytest.approx(silicon["volume"] * 8, abs=1e-5)
    assert result["summary"]["density"] == pytest.approx(silicon["density"])
    assert store.get_material(result["material_id"])["band_gap"] is None


@pytest.mark.parametrize("factors", [[0, 2, 2], [8, 8, 8], [1, 2]])
def test_invalid_supercell(client, silicon, factors):
    assert client.post(
        "/api/transform", json={"material_id": silicon["id"], "factors": factors}
    ).status_code in {400, 422}


def test_spectrum_peak_position_and_width(client):
    x = np.linspace(0, 100, 501)
    y = 5 + 0.02 * x + 10 * np.exp(-(((x - 50) / 3) ** 2) / 2)
    text = "x,y\n" + "\n".join(f"{a},{b}" for a, b in zip(x, y))
    result = client.post("/api/spectrum", json={"text": text, "smooth": 1}).json()
    assert len(result["peaks"]) == 1
    peak = result["peaks"][0]
    assert peak["position"] == pytest.approx(50, abs=0.2)
    assert peak["width_half_prominence"] == pytest.approx(2.35482 * 3, abs=0.03)


@pytest.mark.parametrize(
    "text", ["x,y\n1,2\n1,3\n2,3\n3,4\n4,5", "x,y\n1,nan\n2,3\n3,4\n4,5\n5,6"]
)
def test_invalid_spectrum(client, text):
    assert (
        client.post("/api/spectrum", json={"text": text, "smooth": 1}).status_code
        == 400
    )


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM materials",
        "PRAGMA table_info(materials)",
        "ATTACH DATABASE 'other.db' AS other",
        "SELECT load_extension('a')",
        "SELECT * FROM sqlite_master",
        "UPDATE materials SET name='changed'",
    ],
)
def test_query_cannot_write(client, silicon, sql):
    response = client.post("/api/query", json={"sql": sql})
    assert response.status_code == 400
    assert store.get_material(silicon["id"])["name"] == silicon["name"]


def test_sql_read_and_limit(client, silicon):
    result = client.post(
        "/api/query", json={"sql": "SELECT formula FROM materials WHERE density > 3"}
    ).json()
    assert result["columns"] == ["formula"]
    assert len(result["rows"]) > 0
    limited = store.read_query(
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x<600) SELECT x FROM n"
    )
    assert len(limited["rows"]) == 500 and limited["truncated"]


def test_project_and_edit(client, silicon):
    project = client.post("/api/projects", json={"name": "New project"}).json()
    response = client.patch(
        "/api/materials/" + silicon["id"],
        json={
            "name": "Silicon",
            "project_id": project["id"],
            "tags": ["verified"],
            "notes": "Gap entered for test only",
            "band_gap": 1.12,
        },
    )
    assert response.status_code == 200
    assert client.get("/api/materials?project_id=" + project["id"]).json()["total"] == 1


def test_origin_restriction(client):
    assert (
        client.post(
            "/api/demo", headers={"Origin": "https://untrusted.example"}
        ).status_code
        == 403
    )
    assert client.post("/api/demo", headers={"X-MatPilot": ""}).status_code == 403


def test_backup_consistent(client, silicon, tmp_path):
    response = client.get("/api/backup")
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["schema"] == migrations.SCHEMA_VERSION
        backup = tmp_path / "backup.sqlite3"
        backup.write_bytes(archive.read("materials.sqlite3"))
    with sqlite3.connect(backup) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT count(*) FROM materials").fetchone()[0] == 9


def test_report_escapes_user_content(client, silicon):
    store.update_material(silicon["id"], {"name": "<script>alert(1)</script>"})
    response = client.get("/api/report/" + silicon["id"])
    assert "<script>" not in response.text
    assert "&lt;script&gt;" in response.text


def test_missing_and_delete(client, silicon):
    assert client.delete("/api/materials/" + silicon["id"]).status_code == 200
    assert client.get("/api/materials/" + silicon["id"]).status_code == 404


def test_mp_missing_key(client):
    response = client.post("/api/mp/search", json={"formula": "Si"})
    assert response.status_code == 400
    assert "密钥" in response.json()["detail"]


def test_mcp_web_dispatch(client, silicon):
    response = client.post(
        "/api/tools/call",
        json={"name": "analyze_structure", "arguments": {"material_id": silicon["id"]}},
    )
    assert response.json()["spacegroup_number"] == 227
    assert client.post("/api/tools/call", json={"name": "shell"}).status_code == 400


def test_actual_mcp_client(client, silicon):
    from fastmcp import Client
    from matpilot.mcp_server import mcp

    async def exercise():
        async with Client(mcp) as connection:
            tools = await connection.list_tools()
            assert {
                "analyze_structure",
                "build_crystal",
                "edit_crystal",
                "measure_geometry",
                "generate_calculation_inputs",
            } <= {tool.name for tool in tools}
            result = await connection.call_tool(
                "analyze_structure", {"material_id": silicon["id"]}
            )
            assert not result.is_error
            assert result.data["spacegroup_number"] == 227

    asyncio.run(exercise())
