"""Workflow persistence, scientific invariants and exported artifacts."""

import io

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from matpilot import measurements, science, store
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as client:
        yield client


def test_complete_demo_and_provenance(client):
    response = client.post("/api/demo/workflow")
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["formula"] == "Si"
    assert result["experiment"]["source"] == "synthetic"
    assert result["peaks"][0]["two_theta"] == pytest.approx(28.44, abs=0.1)
    record = client.get("/api/analyses/" + result["analysis_id"]).json()
    assert record["parameters"]["experiment_text"].startswith("two_theta,intensity")
    assert record["parameters"]["structure"]
    assert (
        client.get(
            f"/api/materials/{result['material_id']}/export?fmt=poscar"
        ).status_code
        == 200
    )
    profile = result["profile"]
    text = "x,y\n" + "\n".join(f"{x},{y}" for x, y in zip(profile["x"], profile["y"]))
    spectrum = client.post(
        "/api/spectrum",
        json={"text": text, "smooth": 1, "parent_analysis_id": result["analysis_id"]},
    ).json()
    child = client.get("/api/analyses/" + spectrum["analysis_id"]).json()
    assert child["material_id"] == result["material_id"]
    assert child["parameters"]["parent_analysis_id"] == record["id"]
    assert (
        store.data_dir() / "originals" / child["parameters"]["source_hash"]
    ).read_text(encoding="utf-8") == text


def test_demo_survives_deleted_silicon(client):
    first = client.post("/api/demo/workflow").json()
    client.delete("/api/materials/" + first["material_id"])
    second = client.post("/api/demo/workflow")
    assert second.status_code == 200
    assert second.json()["formula"] == "Si"
    assert client.get("/api/materials").json()["total"] == 9


def test_gaussian_width_and_custom_wavelength():
    structure = next(science.sample_structures())[1].as_dict()
    result = science.xrd(structure, 1.54056, 25, 32, 0.3)
    x, y = map(np.asarray, (result["profile"]["x"], result["profile"]["y"]))
    above = x[y >= 50]
    assert above[-1] - above[0] == pytest.approx(0.3, abs=0.04)
    assert x[np.argmax(y)] == pytest.approx(result["peaks"][0]["two_theta"], abs=0.02)
    assert result["wavelength_angstrom"] == 1.54056
    longer = science.xrd(structure, 1.6, 25, 32, 0.3)
    assert longer["peaks"][0]["two_theta"] > result["peaks"][0]["two_theta"]


@pytest.mark.parametrize(
    "settings", [{"wavelength": 0}, {"wavelength": 4}, {"fwhm": 0}, {"fwhm": 4}]
)
def test_invalid_xrd_parameters(client, settings):
    result = client.post("/api/demo/workflow").json()
    response = client.post(
        "/api/xrd", json={"material_id": result["material_id"], **settings}
    )
    assert response.status_code in {400, 422}


def test_experiment_range_and_normalization(client):
    material_id = client.post("/api/demo/workflow").json()["material_id"]
    text = "x,y\n" + "\n".join(f"{x},{x+2}" for x in range(10, 100))
    result = client.post(
        "/api/xrd",
        json={
            "material_id": material_id,
            "low": 20,
            "high": 80,
            "experiment_text": text,
        },
    ).json()
    assert max(result["experiment"]["normalized"]) == 100
    assert result["experiment"]["x"][0] == 20
    bad = client.post(
        "/api/xrd",
        json={
            "material_id": material_id,
            "low": 110,
            "high": 130,
            "experiment_text": text,
        },
    )
    assert bad.status_code == 400


def tensile_text(percent=False):
    x = np.linspace(0, 0.02, 1001)
    y = np.where(x <= 0.0015, 200000 * x, 300 + 1000 * (x - 0.0015))
    return "strain,stress\n" + "\n".join(
        f"{a*(100 if percent else 1)},{b}" for a, b in zip(x, y)
    )


def test_tensile_known_modulus_and_offset_yield():
    result = measurements.tensile(tensile_text())
    expected_strain = (400 + 300 - 1.5) / 199000
    assert result["modulus_gpa"] == pytest.approx(200)
    assert result["yield_point"]["strain"] == pytest.approx(expected_strain)
    assert result["yield_point"]["stress_mpa"] == pytest.approx(
        300 + 1000 * (expected_strain - 0.0015)
    )
    assert result["uts_mpa"] == pytest.approx(318.5)
    assert result["last_strain_percent"] == pytest.approx(2)
    percent = measurements.tensile(tensile_text(True), strain_unit="percent")
    assert percent["yield_point"] == pytest.approx(result["yield_point"])


def test_elastic_curve_has_no_offset_yield():
    text = "x,y\n" + "\n".join(f"{x},{200000*x}" for x in np.linspace(0, 0.0015, 31))
    result = measurements.tensile(text)
    assert result["yield_point"] is None
    assert result["warnings"]


@pytest.mark.parametrize(
    "text",
    [
        "x,y\n" + "\n".join(f"{i/10000},{i}" for i in [0, 1, 2, 3, 3, 5, 6, 7]),
        "x,y\n" + "\n".join(f"{i/10000},nan" for i in range(8)),
    ],
)
def test_invalid_mechanical_data(client, text):
    assert client.post("/api/mechanical", json={"text": text}).status_code == 400


def test_mechanical_persistence_and_figures(client):
    response = client.post(
        "/api/mechanical",
        json={
            "text": tensile_text(),
            "source_kind": "synthetic",
            "source_name": "test.csv",
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()
    record = store.analysis(result["analysis_id"])
    assert record["kind"] == "拉伸"
    assert (
        store.data_dir() / "originals" / record["parameters"]["source_hash"]
    ).exists()
    png = client.get(
        f"/api/analyses/{record['id']}/figure?fmt=png&width=100&height=80&dpi=150"
    )
    assert png.status_code == 200
    image = Image.open(io.BytesIO(png.content))
    assert image.width == pytest.approx(100 / 25.4 * 150, abs=1)
    assert image.height == pytest.approx(80 / 25.4 * 150, abs=1)
    svg = client.get(f"/api/analyses/{record['id']}/figure?fmt=svg")
    assert b"<svg" in svg.content and b"Synthetic" in svg.content
    assert (
        client.get(f"/api/analyses/{record['id']}/figure?width=10000").status_code
        == 400
    )


def test_xrd_svg_contains_hkl_and_synthetic_label(client):
    result = client.post("/api/demo/workflow").json()
    response = client.get(f"/api/analyses/{result['analysis_id']}/figure?fmt=svg")
    assert response.status_code == 200
    assert b"Synthetic comparison (not measured)" in response.content
    assert b"(1, 1, 1)" in response.content
