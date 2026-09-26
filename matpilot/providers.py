"""Bounded chat-completions adapter, explicit endpoints and local-only policy."""

import hashlib
import json
import time
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, SecretStr, model_validator

from . import credentials, store
from .models import StrictModel


class Config(StrictModel):
    provider: Literal["compatible", "ollama"] = "ollama"
    base_url: str = Field(default="http://127.0.0.1:11434/v1", max_length=1000)
    model: str = Field(default="", max_length=200)
    strict_local: bool = True
    offline_confirmed: bool = False
    timeout: int = Field(default=90, ge=5, le=180)
    max_tokens: int = Field(default=2048, ge=128, le=8192)
    max_rounds: int = Field(default=4, ge=1, le=8)

    @model_validator(mode="after")
    def validate_endpoint(self):
        self.base_url = self.base_url.strip().rstrip("/")
        url = urlsplit(self.base_url)
        if (
            url.username
            or url.password
            or url.query
            or url.fragment
            or not url.hostname
        ):
            raise ValueError("服务地址不能包含凭据、查询参数或片段")
        local = url.hostname in {"127.0.0.1", "localhost", "::1"}
        if url.scheme not in {"https", "http"} or (url.scheme == "http" and not local):
            raise ValueError("非本机服务必须使用 HTTPS")
        if self.provider == "ollama" and (not local or url.path != "/v1"):
            raise ValueError("Ollama 必须使用本机 /v1 地址")
        if self.strict_local and (self.provider != "ollama" or not local):
            raise ValueError("严格本地模式仅允许本机 Ollama；不允许云端或转发端点")
        return self


class ConfigInput(Config):
    api_key: SecretStr = SecretStr("")
    remember_key: bool = False


def setting():
    with store.connection() as db:
        row = db.execute("SELECT value FROM settings WHERE key='ai_config'").fetchone()
    return json.loads(row[0]) if row else None


def configuration():
    saved = setting()
    return Config.model_validate(saved["config"] if saved else {})


def public():
    saved = setting() or {}
    config = configuration()
    persistence = saved.get("credential_storage", "none")
    return {
        **config.model_dump(),
        "credential_storage": persistence,
        "key_present": bool(credentials.get(config.base_url, persistence)),
        "capability": saved.get("capability", "untested"),
        "tested_at": saved.get("tested_at"),
        "configured": bool(saved),
    }


def fingerprint():
    return hashlib.sha256(json.dumps(setting(), sort_keys=True).encode()).hexdigest()


def save(payload):
    config = Config.model_validate(
        payload.model_dump(exclude={"api_key", "remember_key"})
    )
    existing = setting() or {}
    persistence = (
        existing.get("credential_storage", "none")
        if existing.get("config", {}).get("base_url") == config.base_url
        else "none"
    )
    secret = payload.api_key.get_secret_value().strip()
    if len(secret) > 1200 or any(c in secret for c in "\r\n"):
        raise ValueError("API Key 格式或长度无效")
    if secret:
        persistence = credentials.put(
            config.base_url, secret, payload.remember_key, persistence == "os"
        )
    value = {
        "config": config.model_dump(),
        "credential_storage": persistence,
        "capability": "untested",
    }
    with store.connection() as db:
        db.execute(
            "INSERT OR REPLACE INTO settings VALUES('ai_config',?)",
            (json.dumps(value),),
        )
        store.audit(db, "更新模型配置", config.provider, "密钥未写入数据库")
    return public()


def delete_key():
    saved = setting()
    if saved:
        credentials.forget(
            saved["config"]["base_url"], saved.get("credential_storage") == "os"
        )
        saved["credential_storage"] = "none"
        with store.connection() as db:
            db.execute(
                "UPDATE settings SET value=? WHERE key='ai_config'",
                (json.dumps(saved),),
            )
    return public()


def assert_network_allowed():
    if setting() and configuration().strict_local:
        raise ValueError("严格本地模式已启用，联网工具已禁用")


def request(config, method, path, payload=None, native=False):
    saved = setting() or {}
    key = credentials.get(config.base_url, saved.get("credential_storage", "none"))
    headers = {"Authorization": "Bearer " + key} if key and not native else {}
    base = config.base_url.removesuffix("/v1") if native else config.base_url
    started = time.monotonic()
    try:
        with httpx.Client(
            timeout=httpx.Timeout(config.timeout, connect=min(config.timeout, 10)),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            with client.stream(
                method, base + path, headers=headers, json=payload
            ) as response:
                if response.status_code >= 300:
                    raise ValueError(
                        f"模型服务 HTTP {response.status_code}；请检查地址、权限及模型兼容性"
                    )
                data = bytearray()
                for part in response.iter_bytes():
                    data.extend(part)
                    if (
                        len(data) > 2_000_000
                        or time.monotonic() - started > config.timeout
                    ):
                        raise ValueError("模型响应超过大小或时间上限")
                result = json.loads(data)
                if not isinstance(result, dict):
                    raise ValueError("模型响应格式无效")
                return result
    except httpx.TimeoutException:
        raise ValueError("模型请求超时；未自动重试") from None
    except (httpx.RequestError, json.JSONDecodeError):
        raise ValueError("模型连接或响应解析失败；未自动切换服务") from None


def models():
    config = configuration()
    if config.provider == "ollama":
        records = request(config, "GET", "/api/tags", native=True).get("models", [])
        return [
            r["name"]
            for r in records
            if isinstance(r, dict)
            and isinstance(r.get("name"), str)
            and not r.get("remote_host")
            and not r.get("remote_model")
            and "cloud" not in r["name"].lower()
        ][:200]
    records = request(config, "GET", "/models").get("data", [])
    return [
        r["id"] for r in records if isinstance(r, dict) and isinstance(r.get("id"), str)
    ][:200]


def check_local(config):
    if not config.strict_local:
        return
    if not config.offline_confirmed:
        raise ValueError(
            "请先在 Ollama 中禁用云功能并确认；MatPilot 无法代替系统防火墙"
        )
    if "cloud" in config.model.lower():
        raise ValueError("严格本地模式拒绝云模型")
    detail = request(config, "POST", "/api/show", {"model": config.model}, native=True)
    if (
        detail.get("remote_model")
        or detail.get("remote_host")
        or not detail.get("model_info")
    ):
        raise ValueError("无法确认已安装的本地模型；拒绝发送研究数据")


def chat(messages, tools=None, config=None):
    config = config or configuration()
    if not config.model.strip():
        raise ValueError("请先设置模型名称")
    check_local(config)
    body = {
        "model": config.model,
        "messages": messages,
        "max_tokens": config.max_tokens,
        "stream": False,
    }
    if tools:
        body.update(tools=tools, tool_choice="auto", parallel_tool_calls=False)
    result = request(config, "POST", "/chat/completions", body)
    try:
        message = result["choices"][0]["message"]
        if not isinstance(message, dict) or message.get("role") != "assistant":
            raise ValueError()
        content = message.get("content") or ""
        if not isinstance(content, str) or len(content) > 100000:
            raise ValueError()
        calls = message.get("tool_calls", [])
        if not isinstance(calls, list) or len(calls) > 1:
            raise ValueError()
        return {
            "role": "assistant",
            "content": content,
            **({"tool_calls": calls} if calls else {}),
        }
    except (KeyError, IndexError, TypeError, ValueError):
        raise ValueError("模型没有返回受支持的文本或单工具调用") from None


def test_connection():
    saved = setting()
    if not saved:
        raise ValueError("请先保存模型配置")
    schema = {
        "type": "function",
        "function": {
            "name": "connection_probe",
            "description": "Connection probe, no side effects",
            "parameters": {
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"],
                "additionalProperties": False,
            },
        },
    }
    messages = [
        {
            "role": "user",
            "content": "Call connection_probe once with ok=true. Do not use any research data.",
        }
    ]
    capability, detail = "qa_only", "未确认工具能力；仅问答"
    try:
        response = chat(messages, [schema])
        call = response.get("tool_calls", [{}])[0]
        function = call.get("function", {})
        if function.get("name") == "connection_probe" and json.loads(
            function.get("arguments", "{}")
        ) == {"ok": True}:
            capability, detail = "tools", "工具调用探测通过；兼容性仍取决于所选模型"
    except (ValueError, TypeError):
        chat([{"role": "user", "content": "Reply with OK."}])
    saved.update(capability=capability, tested_at=store.now())
    with store.connection() as db:
        current = db.execute(
            "SELECT value FROM settings WHERE key='ai_config'"
        ).fetchone()
        if current and json.loads(current[0])["config"] != saved["config"]:
            raise ValueError("配置在测试过程中已改变，请重新测试")
        db.execute(
            "UPDATE settings SET value=? WHERE key='ai_config'", (json.dumps(saved),)
        )
    return {"capability": capability, "detail": detail, "tested_at": saved["tested_at"]}
