"""Serial queue and idempotent submission contracts."""

import json
import time
import subprocess
import sys
import os

import pytest
from fastapi.testclient import TestClient

from matpilot import assistant, jobs, store
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as value:
        yield value


def test_idempotency_and_serial_execution(client, monkeypatch):
    monkeypatch.setattr(jobs, "executable", lambda: __file__)
    starts = []

    def worker(job_id, payload, engine, elements, result, event):
        starts.append(job_id)
        while not event.is_set() and not jobs.cancellation_requested(job_id):
            time.sleep(0.02)
        result.update(status="cancelled", executed=False)
        jobs.update(job_id, result)
        with jobs._lock:
            jobs._active.pop(job_id, None)

    monkeypatch.setattr(jobs, "_worker", worker)
    material = client.post(
        "/api/model/build",
        json={
            "spacegroup": 225,
            "sites": [{"element": "Cu", "fractional": [0, 0, 0]}],
            "save": True,
        },
    ).json()["material_id"]
    params = {
        "material_id": material,
        "potential_text": "comment\ncomment\ncomment\n1 Cu\n100 0.01 100 0.01 5.0\n",
        "potential_reference": "fixture",
        "idempotency_key": "stable-request",
    }
    first = jobs.start(jobs.JobInput(**params))
    second = jobs.start(jobs.JobInput(**params))
    assert first["analysis_id"] == second["analysis_id"]
    with pytest.raises(ValueError, match="不同参数"):
        jobs.start(jobs.JobInput(**(params | {"steps": 10})))
    queued = jobs.start(
        jobs.JobInput(**(params | {"idempotency_key": "second-request"}))
    )
    deadline = time.monotonic() + 5
    while not starts and time.monotonic() < deadline:
        time.sleep(0.02)
    assert starts == [first["analysis_id"]]
    assert jobs.get(queued["analysis_id"])["status"] == "queued"
    program = "import json,sys; from matpilot import jobs,store; store.initialize(); p=jobs.JobInput(**json.load(sys.stdin)); r=jobs.start(p); print(json.dumps(r)); jobs.cancel(r['analysis_id']); jobs.stop_all()"
    child = subprocess.run(
        [sys.executable, "-c", program],
        input=json.dumps(params),
        text=True,
        capture_output=True,
        timeout=20,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    assert child.returncode == 0, child.stderr
    assert json.loads(child.stdout)["analysis_id"] == first["analysis_id"]
    assert json.loads(child.stdout)["status"] == "running"
    deadline = time.monotonic() + 5
    while len(starts) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert starts == [first["analysis_id"], queued["analysis_id"]]
    jobs.cancel(queued["analysis_id"])


def test_mcp_requests_need_desktop_approval(client):
    material = client.post(
        "/api/model/build",
        json={
            "spacegroup": 225,
            "sites": [{"element": "Cu", "fractional": [0, 0, 0]}],
            "save": True,
        },
    ).json()["material_id"]
    from matpilot.mcp_server import calculate_xrd, get_approval_status

    before = len(store.analyses())
    requested = calculate_xrd(material)
    assert requested["status"] == "awaiting_approval"
    assert "token" not in requested and len(store.analyses()) == before
    assert get_approval_status(requested["request_id"])["status"] == "waiting_tool"
    session = assistant.get(requested["request_id"])
    assistant.approve(
        session["id"],
        assistant.Approval(token=session["pending"]["token"], approve=True),
    )
    assert get_approval_status(requested["request_id"])["results"][0]["analysis_id"]
    assert len(client.get("/api/tools").json()) == 16
    response = client.post(
        "/api/tools/call",
        json={
            "name": "get_approval_status",
            "arguments": {"request_id": requested["request_id"]},
        },
    )
    assert response.status_code == 200 and response.json()["status"] == "idle"
