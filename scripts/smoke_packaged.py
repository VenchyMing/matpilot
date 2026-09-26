"""Verify a native build's API, science, backups and MCP transport."""

import argparse
import asyncio
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import httpx
from fastmcp import Client
from fastmcp.client.transports import StdioTransport


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("release", type=Path)
    args = parser.parse_args()
    if sys.platform == "darwin":
        executable = args.release / "MatPilot.app/Contents/MacOS/MatPilot"
    else:
        executable = args.release / "MatPilotDesktop" / ("MatPilot.exe" if sys.platform == "win32" else "MatPilot")
    executable = executable.resolve()
    assert executable.is_file(), executable
    with tempfile.TemporaryDirectory(prefix="matpilot-smoke-") as directory:
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        with open(Path(directory) / "output.log", "w", encoding="utf-8") as log:
            process = subprocess.Popen([
                str(executable), "--no-browser", "--port", str(port), "--data", directory,
            ], stdout=log, stderr=log)
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{port}", headers={"X-MatPilot": "1"}, timeout=60, trust_env=False) as client:
                    for _ in range(240):
                        assert process.poll() is None, "Packaged process exited early"
                        try:
                            if client.get("/api/health").status_code == 200:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(0.5)
                    else:
                        raise RuntimeError("Packaged API startup timed out")
                    assert client.get("/api/health").json()["version"] == "1.5.0"
                    assert client.get("/").status_code == 200
                    assert client.post("/api/demo").status_code == 200
                    silicon = client.get("/api/materials?query=Si").json()["items"][0]
                    peaks = client.post("/api/xrd", json={"material_id": silicon["id"]}).json()["peaks"]
                    assert abs(peaks[0]["two_theta"] - 28.44) < 0.1
                    workflow = client.post("/api/demo/workflow").json()
                    assert workflow["experiment"]["source"] == "synthetic"
                    fitted = client.post(f"/api/analyses/{workflow['analysis_id']}/xrd-fit", json={"wavelength_confirmed": True})
                    assert fitted.status_code == 200, fitted.text
                    assert fitted.json()["fit"]["converged"]
                    assert client.get(f"/api/analyses/{fitted.json()['analysis_id']}/figure?fmt=svg").status_code == 200
                    assert client.get(f"/api/analyses/{workflow['analysis_id']}/figure?fmt=svg").status_code == 200
                    assert client.get(f"/api/analyses/{workflow['analysis_id']}/figure?fmt=png").content.startswith(b"\x89PNG")
                    tensile_text = client.get("/api/examples/tensile").json()["text"]
                    tensile = client.post("/api/mechanical", json={"text": tensile_text, "source_kind": "synthetic"}).json()
                    assert abs(tensile["modulus_gpa"] - 200) < 0.01
                    model = client.post("/api/model/build", json={"spacegroup":225,"sites":[{"element":"Cu","fractional":[0,0,0]}],"save":True}).json()
                    assert model["summary"]["nsites"] == 4
                    if os.environ.get("MATPILOT_TEST_POTENTIAL"):
                        job_response = client.post("/api/jobs", json={"material_id": model["material_id"],
                            "potential_text": Path(os.environ["MATPILOT_TEST_POTENTIAL"]).read_text(),
                            "potential_reference": "LAMMPS bundled Cu_mishin1.eam.alloy"})
                        assert job_response.status_code == 200, job_response.text
                        job_id = job_response.json()["analysis_id"]
                        for _ in range(150):
                            job = client.get("/api/jobs/" + job_id).json()
                            if job["status"] not in {"running", "queued"}:
                                break
                            time.sleep(0.5)
                        assert job["status"] == "completed", job
                        assert job["executed"] and job["converged"]
                        assert client.post(f"/api/jobs/{job_id}/save").status_code == 200
                        assert client.get(f"/api/jobs/{job_id}/archive.zip").status_code == 200
                    for engine in ["vasp", "qe", "lammps"]:
                        inputs = client.post("/api/model/inputs", json={"material_id":model["material_id"],"engine":engine,"potential":"Cu.eam.alloy"})
                        assert inputs.status_code == 200, inputs.text
                    relaxed = client.post("/api/model/relax", json={"material_id":model["material_id"]})
                    assert relaxed.status_code == 200, relaxed.text
                    assert relaxed.json()["optimization"]["converged"]
                    for fmt in ["cif", "poscar", "xyz", "lammps-data"]:
                        result = client.get(f"/api/materials/{silicon['id']}/export", params={"fmt": fmt})
                        assert result.status_code == 200 and result.content
                    backup = client.get("/api/backup")
                    with zipfile.ZipFile(io.BytesIO(backup.content)) as archive:
                        assert "materials.sqlite3" in archive.namelist()
                    inspected = client.post("/api/backup/inspect", files={"file":("backup.zip",backup.content)})
                    assert inspected.status_code == 200, inspected.text
                    assert inspected.json()["schema"] == 4
                    assert client.delete('/api/materials/'+silicon['id']).status_code == 200
                    assert client.get('/api/materials/'+silicon['id']).status_code == 404
                    assert client.post(f"/api/trash/{silicon['id']}/restore").status_code == 200
                    assert client.get('/api/ai/config').json()['key_present'] is False
                    requested = client.post('/api/ai/sessions',json={'material_ids':[silicon['id']]})
                    assert requested.status_code == 200, requested.text
                    command = client.get("/api/mcp-config").json()["mcpServers"]["matpilot"]["command"]
                    assert Path(command) == executable

                    async def check_mcp():
                        transport = StdioTransport(str(executable), ["--mcp", "--data", directory])
                        async with Client(transport, timeout=60) as mcp:
                            assert len(await mcp.list_tools()) == 16
                            result = await mcp.call_tool("search_local_materials", {"query": "Si"})
                            assert result.data["total"] == 1

                    asyncio.run(check_mcp())
                    client.post("/api/shutdown").raise_for_status()
                process.wait(timeout=20)
                assert process.returncode == 0
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=20)
    report = {"platform": sys.platform, "api": True, "xrd": True,
              "exports": True, "backup": True, "mcp_stdio": True, "shutdown": True,
              "demo_workflow": True, "svg_export": True, "tensile": True,
              "modeling": True, "input_packages": True, "emt": True, "xrd_profile_fit": True,
              "lammps_real": bool(os.environ.get("MATPILOT_TEST_POTENTIAL")),
              "schema":4,"backup_checksums":True,"trash_restore":True,"assistant_session":True,"mcp_tools":16}
    (args.release / "smoke-results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
