"""Review packs and one-click reproduction checks."""

import hashlib
import io
import json
import math
import zipfile

import pytest
from fastapi.testclient import TestClient

from matpilot import repro, store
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


def _import_pack(client, content):
    return client.post(
        "/api/review-packs/import",
        files={"file": ("review-pack.zip", content, "application/zip")},
    )


def _rewrite_pack(content, updates, refresh_manifest=False):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        payloads = {item.filename: archive.read(item) for item in archive.infolist()}
    payloads.update(updates)
    if refresh_manifest:
        manifest = json.loads(payloads["manifest.json"])
        for entry in manifest["files"]:
            if entry["path"] in updates:
                entry["sha256"] = hashlib.sha256(updates[entry["path"]]).hexdigest()
        payloads["manifest.json"] = json.dumps(
            manifest, ensure_ascii=False, indent=2
        ).encode("utf-8")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in payloads.items():
            archive.writestr(name, payload)
    return output.getvalue()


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


def test_import_xrd_fit_pack_in_fresh_environment(client, tmp_path, monkeypatch):
    parent_id = _demo_xrd(client)
    fit = client.post(
        f"/api/analyses/{parent_id}/xrd-fit",
        json={"wavelength_confirmed": True, "initial_fwhm": 0.25},
    )
    external_id = fit.json()["analysis_id"]
    content = client.get(f"/api/analyses/{external_id}/review-pack.zip").content

    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path / "receiving-machine"))
    with TestClient(app, headers={"X-MatPilot": "1"}) as receiver:
        assert receiver.get("/api/analyses/" + external_id).status_code == 404
        response = _import_pack(receiver, content)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["external_analysis_id"] == external_id
        assert report["integrity"] == "通过"
        assert report["check"]["status"] == "一致"
        assert report["check"]["numeric_compared"] > 1000
        assert report["check"]["parent_analysis_id"] == report["imported_analysis_id"]
        assert receiver.get("/api/analyses/" + external_id).status_code == 404
        imported = receiver.get(
            "/api/analyses/" + report["imported_analysis_id"]
        ).json()
        assert imported["material_id"] is None
        assert imported["parameters"]["imported_from"]["analysis_id"] == external_id
        assert (
            imported["parameters"]["imported_from"]["pack_sha256"]
            == report["pack_sha256"]
        )


def test_import_detects_tampering_even_with_refreshed_manifest(client):
    analysis_id = _demo_xrd(client)
    content = client.get(f"/api/analyses/{analysis_id}/review-pack.zip").content
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        result = json.loads(archive.read("result.json"))
    result["peaks"][0]["two_theta"] += 0.5
    tampered = _rewrite_pack(
        content,
        {"result.json": json.dumps(result, ensure_ascii=False).encode("utf-8")},
        refresh_manifest=True,
    )
    response = _import_pack(client, tampered)
    assert response.status_code == 200, response.text
    check = response.json()["check"]
    assert check["status"] == "存在差异"
    assert any("two_theta" in item["path"] for item in check["diffs"])


def test_import_rejects_file_with_stale_manifest(client):
    analysis_id = _demo_xrd(client)
    content = client.get(f"/api/analyses/{analysis_id}/review-pack.zip").content
    tampered = _rewrite_pack(content, {"result.json": b'{"tampered": true}'})
    response = _import_pack(client, tampered)
    assert response.status_code == 400
    assert "完整性校验失败" in response.json()["detail"]


def test_import_rejects_original_input_hash_mismatch(client):
    text = client.get("/api/examples/tensile").json()["text"]
    created = client.post("/api/mechanical", json={"name": "外部拉伸", "text": text})
    analysis_id = created.json()["analysis_id"]
    content = client.get(f"/api/analyses/{analysis_id}/review-pack.zip").content
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        original_name = next(
            name
            for name in archive.namelist()
            if name.startswith("originals/") and name != "originals/experiment.csv"
        )
        original = archive.read(original_name)
    tampered = _rewrite_pack(
        content,
        {original_name: original + b"\n# changed"},
        refresh_manifest=True,
    )
    response = _import_pack(client, tampered)
    assert response.status_code == 400
    assert "原始数据缺失或与参数中的 SHA256 不符" in response.json()["detail"]


def test_import_reports_software_version_change(client, monkeypatch):
    analysis_id = _demo_xrd(client)
    content = client.get(f"/api/analyses/{analysis_id}/review-pack.zip").content
    monkeypatch.setattr(repro, "__version__", "9.9.9-test")
    response = _import_pack(client, content)
    assert response.status_code == 200, response.text
    version = response.json()["check"]["version_check"]
    assert version["status"] == "存在变化"
    assert version["recorded"] != version["current"]
    assert "不能据此确定因果关系" in version["message"]


def test_import_rejects_unsafe_archive_path(client):
    analysis_id = _demo_xrd(client)
    content = client.get(f"/api/analyses/{analysis_id}/review-pack.zip").content
    tampered = _rewrite_pack(content, {"../escape.json": b"{}"})
    response = _import_pack(client, tampered)
    assert response.status_code == 400
    assert "非法路径" in response.json()["detail"]


def test_import_spectrum_pack_in_fresh_environment(client, tmp_path, monkeypatch):
    text = "x,y\n" + "\n".join(
        f"{x},{5 + 0.02 * x + 10 * math.exp(-(((x - 50) / 3) ** 2) / 2)}"
        for x in range(101)
    )
    created = client.post("/api/spectrum", json={"name": "外部光谱", "text": text})
    assert created.status_code == 200, created.text
    external_id = created.json()["analysis_id"]
    content = client.get(f"/api/analyses/{external_id}/review-pack.zip").content

    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path / "spectrum-receiver"))
    with TestClient(app, headers={"X-MatPilot": "1"}) as receiver:
        response = _import_pack(receiver, content)
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["check"]["status"] == "一致"
        assert report["check"]["numeric_compared"] > 0
        assert report["external_analysis_id"] == external_id
