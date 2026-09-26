"""Numerical ground truth, task lifecycle and optional real LAMMPS integration."""

import io
import json
import os
from pathlib import Path
import time
import zipfile

import numpy as np
import pytest
from fastapi.testclient import TestClient

from matpilot import figures, jobs, services, store, xrd_fit
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as client:
        yield client


def pattern(eta=0.35):
    x = np.linspace(20, 70, 2501)
    peaks = [
        {"two_theta": 28.5, "intensity": 100, "hkl": "111"},
        {"two_theta": 47.2, "intensity": 55, "hkl": "220"},
        {"two_theta": 56.1, "intensity": 30, "hkl": "311"},
    ]
    y = 345 * xrd_fit.profile(x, peaks, 0.12, 0.28, eta) + 20 + 0.3 * (x - x.mean())
    return {
        "peaks": peaks,
        "range": [20, 70],
        "formula": "Si",
        "experiment": {
            "x": x.tolist(),
            "raw": y.tolist(),
            "source": "synthetic",
            "name": "ground truth",
        },
    }


@pytest.mark.parametrize(
    "shape,eta", [("gaussian", 0), ("lorentzian", 1), ("pseudo_voigt", 0.35)]
)
def test_profile_ground_truth(shape, eta):
    fitted = xrd_fit.fit_pattern(
        pattern(eta), xrd_fit.FitInput(shape=shape, wavelength_confirmed=True)
    )
    assert fitted["converged"]
    assert fitted["zero_shift_deg"] == pytest.approx(0.12, abs=1e-6)
    assert fitted["fwhm_deg"] == pytest.approx(0.28, abs=1e-6)
    assert fitted["lorentz_fraction"] == pytest.approx(eta, abs=1e-6)
    assert fitted["intensity_scale"] == pytest.approx(345, rel=1e-5)
    assert fitted["background_slope_per_deg"] == pytest.approx(0.3, rel=1e-5)
    assert fitted["rwp_equal_weight_percent"] < 0.001
    assert np.max(np.abs(fitted["residual"])) < 0.001


def test_fit_validation_and_export(client):
    result = pattern()
    with pytest.raises(ValueError, match="波长"):
        xrd_fit.fit_pattern(result, xrd_fit.FitInput())
    with pytest.raises(ValueError, match="边界"):
        xrd_fit.fit_pattern(
            result, xrd_fit.FitInput(initial_shift=0.5, wavelength_confirmed=True)
        )
    aid = store.save_analysis(
        "XRD", "ground truth", None, {"experiment_source": "synthetic"}, result
    )
    response = client.post(
        f"/api/analyses/{aid}/xrd-fit", json={"wavelength_confirmed": True}
    )
    assert response.status_code == 200, response.text
    saved = store.analysis(response.json()["analysis_id"])
    assert saved["parameters"]["parent_analysis_id"] == aid
    assert "fit" not in store.analysis(aid)["result"]
    assert saved["result"]["experiment"]["source"] == "synthetic"
    assert b"<svg" in figures.render(saved, "svg")
    assert figures.render(saved, "png").startswith(b"\x89PNG")


def test_boundary_and_constant_background():
    p = pattern()
    fit = xrd_fit.fit_pattern(
        p,
        xrd_fit.FitInput(
            max_shift=0.05, wavelength_confirmed=True, background="constant"
        ),
    )
    assert fit["zero_shift_deg"] == pytest.approx(0.05, abs=1e-5)
    assert any("边界" in w for w in fit["warnings"])
    p["experiment"]["raw"] = [1] * len(p["experiment"]["x"])
    with pytest.raises(ValueError, match="常数"):
        xrd_fit.fit_pattern(p, xrd_fit.FitInput(wavelength_confirmed=True))


def copper(client):
    return client.post(
        "/api/model/build",
        json={
            "name": "Cu",
            "spacegroup": 225,
            "sites": [{"element": "Cu", "fractional": [0, 0, 0]}],
            "save": True,
        },
    ).json()["material_id"]


POTENTIAL_HEADER = "comment\ncomment\ncomment\n1 Cu\n100 0.01 100 0.01 5.0\n"


def test_potential_validation(client):
    assert jobs.validate_potential(POTENTIAL_HEADER, ["Cu"]) == ["Cu"]
    for text, elements in [
        ("bad", ["Cu"]),
        (POTENTIAL_HEADER, ["Si"]),
        (POTENTIAL_HEADER.replace("comment", "UNITS: real", 1), ["Cu"]),
    ]:
        with pytest.raises(ValueError):
            jobs.validate_potential(text, elements)
    assert (
        client.post("/api/engine", json={"executable": "relative.exe"}).status_code
        == 400
    )


def test_recover_interrupted_job(client):
    aid = store.save_analysis("LAMMPS", "interrupted", None, {}, {"status": "running"})
    jobs.recover()
    assert jobs.get(aid)["status"] == "interrupted"
    assert client.post(f"/api/jobs/{aid}/save").status_code == 400


def test_parse_convergence_log():
    log = "Step PotEng Fmax Fnorm Press\n0 -14 1 2 10\n1 -15 .01 .02 20\nLoop time\nStopping criterion = max iterations\n"
    rows, reason = jobs.parse_log(log)
    assert len(rows) == 2 and rows[-1]["energy_ev"] == -15
    assert reason == "max iterations"
    assert jobs.parse_log("Step PotEng Fmax Fnorm Press\n0 nan 1 2 3")[0] == []


def wait_job(aid):
    for _ in range(300):
        result = jobs.get(aid)
        if result["status"] in jobs.TERMINAL:
            return result
        time.sleep(0.1)
    raise AssertionError("job did not finish")


@pytest.mark.parametrize(
    "action,expected",
    [("cancel", "cancelled"), ("timeout", "timeout"), ("fail", "failed")],
)
def test_job_lifecycle(client, monkeypatch, action, expected):
    class FakeProcess:
        returncode = None

        def __init__(self, *args, **kwargs):
            if action == "fail":
                self.returncode = 1

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -1

        def wait(self, **kwargs):
            return self.returncode

    monkeypatch.setattr(jobs.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(jobs, "executable", lambda: __file__)
    payload = jobs.JobInput(
        material_id=copper(client),
        potential_text=POTENTIAL_HEADER,
        potential_reference="fixture",
        timeout=5,
    )
    result = jobs.start(payload)
    if action == "cancel":
        jobs.cancel(result["analysis_id"])
    elif action == "timeout":
        queued = jobs.start(payload)
        assert queued["analysis_id"] != result["analysis_id"]
        assert queued["status"] == "queued"
        assert jobs.cancel(queued["analysis_id"])["status"] == "cancelled"
    final = wait_job(result["analysis_id"])
    assert final["status"] == expected
    assert "structure" not in final


@pytest.mark.skipif(
    not os.environ.get("MATPILOT_TEST_POTENTIAL"),
    reason="optional installed LAMMPS integration",
)
def test_real_lammps_end_to_end(client):
    mid = copper(client)
    supercell = client.post(
        "/api/model/edit",
        json={
            "material_id": mid,
            "operation": "supercell",
            "factors": [2, 2, 2],
            "save": True,
        },
    ).json()["material_id"]
    perturbed = client.post(
        "/api/model/edit",
        json={
            "material_id": supercell,
            "operation": "site",
            "site_index": 1,
            "site": {"element": "Cu", "fractional": [0.025, 0.01, 0]},
            "save": True,
        },
    ).json()["material_id"]
    potential = Path(os.environ["MATPILOT_TEST_POTENTIAL"]).read_text()
    payload = {
        "material_id": perturbed,
        "potential_text": potential,
        "potential_reference": "LAMMPS bundled Cu Mishin potential",
        "steps": 500,
    }
    response = client.post("/api/jobs", json=payload)
    assert response.status_code == 200, response.text
    aid = response.json()["analysis_id"]
    result = wait_job(aid)
    assert result["status"] == "completed", result
    assert result["converged"] and result["executed"]
    assert result["summary"]["nsites"] == 32
    assert result["trajectory"][-1]["energy_ev"] < result["trajectory"][0]["energy_ev"]
    assert result["trajectory"][-1]["energy_ev"] / 32 == pytest.approx(-3.54, abs=0.05)
    saved = client.post(f"/api/jobs/{aid}/save").json()
    assert saved == client.post(f"/api/jobs/{aid}/save").json()
    assert saved["material_id"] != perturbed
    archive = client.get(f"/api/jobs/{aid}/archive.zip")
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert {
            "in.matpilot",
            "structure.data",
            "final.data",
            "potential.eam.alloy",
            "console.log",
            "record.json",
        } <= set(z.namelist())
    backup = client.get("/api/backup")
    with zipfile.ZipFile(io.BytesIO(backup.content)) as z:
        assert "originals/" + result["potential_sha256"] in z.namelist()
    limited = client.post("/api/jobs", json={**payload, "steps": 1}).json()
    assert wait_job(limited["analysis_id"])["status"] == "unconverged"
