"""Reference geometry, provenance, input round trips and solver bounds."""

import io
import json
import zipfile

import numpy as np
import pytest
from ase.io import read
from fastapi.testclient import TestClient
from pymatgen.core import Structure
from pymatgen.io.vasp.inputs import Incar, Kpoints, Poscar

from matpilot import modeling, services, store
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as client:
        yield client


def copper(client):
    response = client.post(
        "/api/model/build",
        json={
            "name": "Cu",
            "spacegroup": 225,
            "sites": [{"element": "Cu", "fractional": [0, 0, 0]}],
            "save": True,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_fcc_build_and_provenance(client):
    result = copper(client)
    assert result["summary"]["nsites"] == 4
    assert result["summary"]["volume"] == pytest.approx(3.615**3)
    assert result["summary"]["spacegroup_number"] == 225
    parent = store.get_material(result["material_id"])
    edited = client.post(
        "/api/model/edit",
        json={"material_id": parent["id"], "operation": "vacancy", "site_index": 2},
    ).json()
    assert edited["summary"]["nsites"] == 3
    assert store.list_materials()["total"] == 1
    saved = client.post(
        "/api/model/edit",
        json={
            "material_id": parent["id"],
            "operation": "vacancy",
            "site_index": 2,
            "save": True,
        },
    ).json()
    record = store.analysis(saved["analysis_id"])
    assert record["parameters"]["parent_structure"] == parent["structure"]
    assert record["parameters"]["parent_sha256"] == modeling.source_snapshot(
        parent["structure"]
    )
    assert store.get_material(saved["material_id"])["band_gap"] is None
    assert store.get_material(parent["id"])["structure"] == parent["structure"]
    backup = client.get("/api/backup")
    with zipfile.ZipFile(io.BytesIO(backup.content)) as z:
        assert "materials.sqlite3" in z.namelist()


def test_minimum_image_geometry(client):
    mid = copper(client)["material_id"]
    result = client.post(
        "/api/model/measure", json={"material_id": mid, "indices": [1, 2]}
    ).json()
    assert result["value"] == pytest.approx(3.615 / 2**0.5)
    angle = client.post(
        "/api/model/measure", json={"material_id": mid, "indices": [1, 2, 3]}
    ).json()
    assert angle["value"] == pytest.approx(60)
    bad = client.post(
        "/api/model/measure", json={"material_id": mid, "indices": [1, 1]}
    )
    assert bad.status_code == 400


def test_edit_insert_cell_and_standardization(client):
    parent = copper(client)
    mid = parent["material_id"]
    replacement = client.post(
        "/api/model/edit",
        json={
            "material_id": mid,
            "operation": "site",
            "site_index": 1,
            "site": {"element": "Ni", "fractional": [0, 0, 0]},
        },
    ).json()
    assert "Ni" in replacement["summary"]["elements"]
    assert replacement["summary"]["nsites"] == 4
    insert = client.post(
        "/api/model/edit",
        json={
            "material_id": mid,
            "operation": "insert",
            "site": {"element": "H", "fractional": [0.25, 0.25, 0.25]},
        },
    ).json()
    assert insert["summary"]["nsites"] == 5
    primitive = client.post(
        "/api/model/edit",
        json={"material_id": mid, "operation": "primitive", "save": True},
    ).json()
    assert primitive["summary"]["nsites"] == 1
    conventional = client.post(
        "/api/model/edit",
        json={"material_id": primitive["material_id"], "operation": "conventional"},
    ).json()
    assert conventional["summary"]["nsites"] == 4
    expanded = client.post(
        "/api/model/edit",
        json={"material_id": mid, "operation": "supercell", "factors": [2, 2, 2]},
    ).json()
    assert expanded["summary"]["nsites"] == 32
    assert expanded["summary"]["density"] == pytest.approx(parent["summary"]["density"])
    newcell = {"a": 4, "b": 4, "c": 4, "alpha": 90, "beta": 90, "gamma": 90}
    changed = client.post(
        "/api/model/edit",
        json={"material_id": mid, "operation": "cell", "cell": newcell},
    ).json()
    assert changed["summary"]["volume"] == 64
    assert np.allclose(
        Structure.from_dict(changed["structure"]).frac_coords,
        Structure.from_dict(parent["structure"]).frac_coords,
    )


def test_slab_projected_vacuum_and_invalid_miller(client):
    mid = copper(client)["material_id"]
    result = client.post(
        "/api/model/edit",
        json={
            "material_id": mid,
            "operation": "slab",
            "miller": [1, 1, 1],
            "vacuum": 15,
            "slab_size": 10,
        },
    )
    assert result.status_code == 200, result.text
    slab = Structure.from_dict(result.json()["structure"])
    a, b, c = slab.lattice.matrix
    n = np.cross(a, b) / np.linalg.norm(np.cross(a, b))
    gap = abs(np.dot(c, n)) - np.ptp(slab.cart_coords @ n)
    assert gap >= 15
    assert (
        client.post(
            "/api/model/edit",
            json={"material_id": mid, "operation": "slab", "miller": [0, 0, 0]},
        ).status_code
        == 400
    )


@pytest.mark.parametrize(
    "patch",
    [
        {"cell": {"alpha": 10, "beta": 10, "gamma": 170}},
        {"sites": [{"element": "Xx", "fractional": [0, 0, 0]}]},
        {
            "sites": [
                {"element": "Cu", "fractional": [0, 0, 0]},
                {"element": "Cu", "fractional": [0, 0, 0]},
            ]
        },
        {"spacegroup": 500},
    ],
)
def test_build_rejects_invalid_models(client, patch):
    response = client.post(
        "/api/model/build",
        json={"sites": [{"element": "Cu", "fractional": [0, 0, 0]}], **patch},
    )
    assert response.status_code in {400, 422}
    assert store.list_materials()["total"] == 0


def test_export_inputs_roundtrip_and_snapshot(client):
    mid = copper(client)["material_id"]
    for engine in ["vasp", "qe", "lammps"]:
        response = client.post(
            "/api/model/inputs",
            json={"material_id": mid, "engine": engine, "potential": "Cu.eam.alloy"},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["manifest"]["executed"] is False
        assert result["manifest"]["status"] == "input_generated"
        with zipfile.ZipFile(
            io.BytesIO(
                client.get(
                    "/api/analyses/" + result["analysis_id"] + "/inputs.zip"
                ).content
            )
        ) as z:
            assert json.loads(z.read("manifest.json"))["engine"] == engine
            assert "POTCAR" not in z.namelist()
        files = result["files"]
        if engine == "vasp":
            assert len(Poscar.from_str(files["POSCAR"]).structure) == 4
            assert Incar.from_str(files["INCAR"])["NSW"] == 100
            assert Kpoints.from_str(files["KPOINTS"]).kpts[0] == (4, 4, 4)
        elif engine == "qe":
            assert len(read(io.StringIO(files["pw.in"]), format="espresso-in")) == 4
            assert "Cu.UPF" in files["pw.in"]
        else:
            assert (
                len(
                    read(
                        io.StringIO(files["structure.data"]),
                        format="lammps-data",
                        atom_style="atomic",
                    )
                )
                == 4
            )
            assert "pair_coeff * * Cu.eam.alloy Cu" in files["in.matpilot"]
        assert (
            store.analysis(result["analysis_id"])["parameters"]["structure_sha256"]
            == result["manifest"]["structure_sha256"]
        )
    for potential in ["", "../secret", "foo\nrun 100", "foo;exec"]:
        assert client.post(
            "/api/model/inputs",
            json={"material_id": mid, "engine": "lammps", "potential": potential},
        ).status_code in {400, 422}


def test_local_relaxation_energy_decreases_and_rejects_silicon(client):
    mid = copper(client)["material_id"]
    moved = client.post(
        "/api/model/edit",
        json={
            "material_id": mid,
            "operation": "site",
            "site_index": 1,
            "site": {"element": "Cu", "fractional": [0.025, 0, 0]},
            "save": True,
        },
    ).json()
    result = client.post(
        "/api/model/relax",
        json={"material_id": moved["material_id"], "steps": 100, "fmax": 0.03},
    )
    assert result.status_code == 200, result.text
    data = result.json()
    steps = data["optimization"]["trajectory"]
    assert steps[-1]["energy_ev"] < steps[0]["energy_ev"]
    assert steps[-1]["fmax_ev_angstrom"] < 0.03
    assert data["optimization"]["converged"] is True
    assert np.allclose(
        Structure.from_dict(data["structure"]).lattice.matrix,
        Structure.from_dict(moved["structure"]).lattice.matrix,
    )
    unfinished = client.post(
        "/api/model/relax",
        json={"material_id": moved["material_id"], "steps": 1, "fmax": 0.005},
    ).json()
    assert unfinished["optimization"]["converged"] is False
    client.post("/api/demo")
    si = store.list_materials(element="Si")["items"][0]
    assert (
        client.post("/api/model/relax", json={"material_id": si["id"]}).status_code
        == 400
    )


def test_mcp_uses_validated_shared_modeling(client):
    result = services.call_tool(
        "build_crystal",
        {"spacegroup": 225, "sites": [{"element": "Cu", "fractional": [0, 0, 0]}]},
    )
    assert result["summary"]["nsites"] == 4
    assert store.list_materials()["total"] == 0
    mid = copper(client)["material_id"]
    assert services.call_tool(
        "measure_geometry", {"material_id": mid, "indices": [1, 2]}
    )["value"] == pytest.approx(3.615 / 2**0.5)
