"""Approval, scope, idempotency and model failure tests using fixture responses."""

import json

import pytest
from fastapi.testclient import TestClient

from matpilot import assistant, providers, services, store
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as client:
        services.seed_demo()
        providers.save(
            providers.ConfigInput(
                provider="compatible",
                base_url="https://example.test/v1",
                strict_local=False,
                model="fixture",
            )
        )
        saved = providers.setting()
        saved["capability"] = "tools"
        with store.connection() as db:
            db.execute(
                "UPDATE settings SET value=? WHERE key='ai_config'",
                (json.dumps(saved),),
            )
        yield client


def prepare(client, monkeypatch, tool="calculate_xrd", outside=False):
    items = store.list_materials()["items"]
    material_id = items[0]["id"]
    session = client.post(
        "/api/ai/sessions", json={"material_ids": [material_id]}
    ).json()
    draft = client.post(
        f"/api/ai/sessions/{session['id']}/draft", json={"message": "Calculate XRD"}
    ).json()
    assert draft["status"] == "preview" and not store.analyses()
    calls = []

    def response(*args):
        calls.append(args)
        return {
            "role": "assistant",
            "content": "Proposed calculation",
            "tool_calls": [
                {
                    "id": "call1",
                    "type": "function",
                    "function": {
                        "name": tool,
                        "arguments": json.dumps(
                            {"material_id": items[1]["id"] if outside else material_id}
                        ),
                    },
                }
            ],
        }

    monkeypatch.setattr(providers, "chat", response)
    sent = client.post(
        f"/api/ai/sessions/{session['id']}/send", json={"token": draft["preview_token"]}
    ).json()
    assert len(calls) == 1
    return sent


def test_end_to_end_requires_both_approvals_and_returns_real_record(
    client, monkeypatch
):
    session = prepare(client, monkeypatch)
    assert session["status"] == "waiting_tool"
    assert not store.analyses()
    token = session["pending"]["token"]
    approved = client.post(
        f"/api/ai/sessions/{session['id']}/approve",
        json={"token": token, "approve": True},
    ).json()
    assert approved["last_tool_result"]["analysis_id"]
    result = store.analysis(approved["results"][0]["analysis_id"])
    assert result["kind"] == "XRD" and result["result"]["peaks"]
    assert result["id"] in approved["scope"]["analysis_ids"]
    assert (
        client.post(
            f"/api/ai/sessions/{session['id']}/approve",
            json={"token": token, "approve": True},
        ).status_code
        == 400
    )
    assert len(store.analyses()) == 1
    audit = client.get("/api/ai/audit").json()[0]
    assert audit["status"] == "completed" and audit["result_id"] == result["id"]
    assert audit["arguments"]["fwhm"] == 0.15


def test_decline_never_executes(client, monkeypatch):
    session = prepare(client, monkeypatch)
    result = client.post(
        f"/api/ai/sessions/{session['id']}/approve",
        json={"token": session["pending"]["token"], "approve": False},
    ).json()
    assert not store.analyses()
    assert result["last_tool_result"]["status"] == "declined_by_user"


@pytest.mark.parametrize("tool,outside", [("shell", False), ("calculate_xrd", True)])
def test_denies_unknown_and_out_of_scope_tools(client, monkeypatch, tool, outside):
    result = prepare(client, monkeypatch, tool, outside)
    assert result["status"] == "idle" and result["error"]
    assert not store.analyses()


def test_preview_invalidated_on_endpoint_change(client, monkeypatch):
    session = assistant.create(assistant.Scope())
    preview = assistant.draft(session["id"], assistant.Draft(message="test"))
    providers.save(
        providers.ConfigInput(
            provider="compatible",
            base_url="https://other.test/v1",
            strict_local=False,
            model="other",
        )
    )
    monkeypatch.setattr(
        providers, "chat", lambda *a: pytest.fail("must not contact changed endpoint")
    )
    assert (
        client.post(
            f"/api/ai/sessions/{session['id']}/send",
            json={"token": preview["preview_token"]},
        ).status_code
        == 400
    )


def test_audit_redaction_and_safe_history(client):
    value = assistant.clean(
        {
            "api_key": "SECRET",
            "max_tokens": 1024,
            "token": "approval-hash",
            "message": "sk-abcdefghijklmnopqrstuv",
        }
    )
    assert value["api_key"] == "[REDACTED]" and value["max_tokens"] == 1024
    assert value["token"] == "approval-hash" and "sk-" not in value["message"]


def test_compare_and_swap_prevents_repeat_write(client):
    session = assistant.create(assistant.Scope())
    stale = dict(session)
    assistant.save(session)
    with pytest.raises(ValueError, match="更新"):
        assistant.save(stale)
