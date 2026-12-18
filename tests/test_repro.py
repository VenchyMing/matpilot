"""Review packs and one-click reproduction checks."""

import hashlib
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from matpilot import store
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as client:
        yield client


def _demo_xrd(client):
    response = client.post("/api/demo/workflow")
    assert response.status_code == 200, response.text
    return response.json()["analysis_id"]


def test_review_pack_contents_and_hashes(client):
    analysis_id = _demo_xrd(client)
    response = client.get(f"/api/analyses/{analysis_id}/review-pack.zip")
    assert response.status_code == 200, response.text
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = set(archive.namelist())
    assert {"manifest.json", "parameters.json", "result.json", "README.txt"} <= names
    assert "originals/experiment.csv" in names

    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["analysis"]["id"] == analysis_id
    assert manifest["analysis"]["kind"] == "XRD"
    for entry in manifest["files"]:
        data = archive.read(entry["path"])
        assert hashlib.sha256(data).hexdigest() == entry["sha256"]

    parameters = json.loads(archive.read("parameters.json"))
    assert (
        archive.read("originals/experiment.csv").decode("utf-8")
        == parameters["experiment_text"]
    )
    assert "不构成" in manifest["note"] or "不证明" in manifest["note"]


def test_reproduce_xrd_consistent(client):
    analysis_id = _demo_xrd(client)
    response = client.post(f"/api/analyses/{analysis_id}/reproduce")
    assert response.status_code == 200, response.text
    check = response.json()
    assert check["status"] == "一致"
    assert check["numeric_compared"] > 100
    assert check["max_abs_diff"] == 0
    saved = client.get("/api/analyses/" + check["analysis_id"]).json()
    assert saved["kind"] == "复核"
    assert saved["parameters"]["parent_analysis_id"] == analysis_id
    # 原记录不被修改
    original = client.get("/api/analyses/" + analysis_id).json()
    assert original["kind"] == "XRD"


def test_reproduce_detects_tampering(client):
    analysis_id = _demo_xrd(client)
    record = store.analysis(analysis_id)
    record["result"]["peaks"][0]["two_theta"] += 0.5
    with store.connection() as db:
        db.execute(
            "UPDATE analyses SET result=? WHERE id=?",
            (json.dumps(record["result"], ensure_ascii=False), analysis_id),
        )
    response = client.post(f"/api/analyses/{analysis_id}/reproduce")
    assert response.status_code == 200, response.text
    check = response.json()
    assert check["status"] == "存在差异"
    assert check["diff_count"] > 0
    assert any("two_theta" in d["path"] for d in check["diffs"])


def test_reproduce_xrd_fit(client):
    parent_id = _demo_xrd(client)
    fit = client.post(
        f"/api/analyses/{parent_id}/xrd-fit",
        json={"wavelength_confirmed": True, "initial_fwhm": 0.25},
    )
    assert fit.status_code == 200, fit.text
    fit_id = fit.json()["analysis_id"]
    response = client.post(f"/api/analyses/{fit_id}/reproduce")
    assert response.status_code == 200, response.text
    check = response.json()
    assert check["status"] == "一致"
    assert check["numeric_compared"] > 1000


def test_reproduce_tensile(client):
    text = client.get("/api/examples/tensile").json()["text"]
    response = client.post(
        "/api/mechanical", json={"name": "复现用拉伸", "text": text}
    )
    assert response.status_code == 200, response.text
    analysis_id = response.json()["analysis_id"]
    check = client.post(f"/api/analyses/{analysis_id}/reproduce").json()
    assert check["status"] == "一致"
    assert check["numeric_compared"] > 0


def test_reproduce_rejects_engine_and_unknown_kinds(client):
    lammps_id = store.save_analysis("LAMMPS", "引擎任务", None, {}, {"status": "completed"})
    response = client.post(f"/api/analyses/{lammps_id}/reproduce")
    assert response.status_code == 400
    assert "不自动重跑" in response.json()["detail"]
    unknown_id = store.save_analysis("建模", "建模记录", None, {}, {})
    response = client.post(f"/api/analyses/{unknown_id}/reproduce")
    assert response.status_code == 400
    assert "暂不支持" in response.json()["detail"]
