"""Provider contract tests use fixtures, not real cloud/local inference."""

import json
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from matpilot import backups, credentials, providers, store
from matpilot.server import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MATPILOT_DATA", str(tmp_path))
    with TestClient(app, headers={"X-MatPilot": "1"}) as result:
        yield result
    credentials._session.clear()


def config(client, **values):
    data = {
        "provider": "compatible",
        "base_url": "https://example.test/v1",
        "strict_local": False,
        "model": "fixture-model",
        **values,
    }
    response = client.post("/api/ai/config", json=data)
    assert response.status_code == 200, response.text
    return response.json()


def test_session_key_not_persisted(client):
    result = config(client, api_key="fixture-secret-do-not-store")
    assert result["key_present"] and result["credential_storage"] == "session"
    with store.connection() as db:
        assert "fixture-secret" not in str(list(db.iterdump()))
    assert b"fixture-secret" not in backups.create()
    assert "fixture-secret" not in client.get("/api/ai/config").text
    assert client.delete("/api/ai/key").json()["key_present"] is False


def test_os_failure_falls_back_to_memory(client, monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(credentials, "os_store", unavailable)
    assert (
        config(client, api_key="fixture-key", remember_key=True)["credential_storage"]
        == "session"
    )


@pytest.mark.skipif(os.name != "nt", reason="Windows Credential Manager only")
def test_windows_credential_roundtrip(client):
    endpoint = "https://credential-fixture.invalid/v1"
    name = credentials.identity(endpoint)
    try:
        credentials.os_store(name, "fixture-value-not-a-real-api-key")
        assert credentials.os_store(name) == "fixture-value-not-a-real-api-key"
    finally:
        credentials.os_store(name, delete=True)
    assert credentials.os_store(name) == ""


@pytest.mark.parametrize(
    "url",
    [
        "http://remote.test/v1",
        "https://key@example.test/v1",
        "https://example.test/v1?key=secret",
        "file:///secret",
    ],
)
def test_endpoint_validation(client, url):
    assert (
        client.post(
            "/api/ai/config",
            json={"base_url": url, "provider": "compatible", "strict_local": False},
        ).status_code
        == 422
    )


def test_local_mode_blocks_cloud_and_mp(client):
    assert (
        client.post(
            "/api/ai/config",
            json={
                "provider": "compatible",
                "strict_local": True,
                "base_url": "https://example.test/v1",
            },
        ).status_code
        == 422
    )
    assert client.post("/api/ai/config", json={}).status_code == 200
    assert "联网工具" in client.post("/api/mp/search", json={"formula": "Si"}).text


def test_local_model_must_be_installed_not_remote(client, monkeypatch):
    client.post(
        "/api/ai/config", json={"model": "test-local", "offline_confirmed": True}
    )
    monkeypatch.setattr(
        providers,
        "request",
        lambda *args, **kwargs: {
            "remote_model": "hidden-cloud",
            "model_info": {"size": 3},
        },
    )
    with pytest.raises(ValueError, match="本地模型"):
        providers.chat([{"role": "user", "content": "private research"}])


def test_probe_tool_and_qa_capabilities(client, monkeypatch):
    config(client)
    monkeypatch.setattr(
        providers,
        "chat",
        lambda *args, **kwargs: {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"function": {"name": "connection_probe", "arguments": '{"ok":true}'}}
            ],
        },
    )
    assert client.post("/api/ai/test").json()["capability"] == "tools"
    monkeypatch.setattr(
        providers,
        "chat",
        lambda *args, **kwargs: {"role": "assistant", "content": "OK"},
    )
    assert client.post("/api/ai/test").json()["capability"] == "qa_only"


def test_transport_no_redirect_or_proxy_and_no_error_echo(client, monkeypatch):
    config(client, api_key="fixture-key")
    real = httpx.Client

    def transport(request):
        assert request.headers["authorization"] == "Bearer fixture-key"
        return httpx.Response(401, json={"error": "secret echoed fixture-key"})

    def replacement(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return real(transport=httpx.MockTransport(transport), **kwargs)

    monkeypatch.setattr(providers.httpx, "Client", replacement)
    with pytest.raises(ValueError, match="HTTP 401") as error:
        providers.request(providers.configuration(), "GET", "/models")
    assert "fixture-key" not in str(error.value)
