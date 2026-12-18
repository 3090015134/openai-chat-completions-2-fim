import json

import httpx
import pytest
import respx
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app

BASE = "http://downstream.test/v1"


@pytest.fixture()
def settings():
    s = Settings()
    s.upstream.base_url = BASE
    s.upstream.api_key = "sk-test"
    s.collector.enabled = False
    s.models["fim-default"] = s.model_for("x").model_copy(
        update={"upstream_model": "downstream-model", "max_tokens_cap": 128}
    )
    return s


@pytest.fixture()
async def client(settings):
    app = create_app(settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        # 手动驱动 lifespan
        async with app.router.lifespan_context(app):
            yield c


def chat_body(content: str, finish: str = "stop", usage: dict | None = None) -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "downstream-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish,
            }
        ],
        "usage": usage or {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


# ── 非流式 ────────────────────────────────────────────────
@respx.mock
async def test_non_stream_basic(client):
    route = respx.post(f"{BASE}/chat/completions").respond(200, json=chat_body("    return x + 1"))
    resp = await client.post(
        "/v1/completions",
        json={"model": "fim-default", "prompt": "def f():\n", "suffix": "\nprint(f())"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["object"] == "text_completion"
    assert data["choices"][0]["text"] == "    return x + 1"
    assert data["choices"][0]["finish_reason"] == "stop"
    assert data["usage"]["total_tokens"] == 15

    sent = json.loads(route.calls[0].request.content)
    assert sent["model"] == "downstream-model"
    assert sent["messages"][0]["role"] == "system"
    assert "<prefix>\ndef f():\n</prefix>" in sent["messages"][1]["content"]
    # suffix 原始值以换行开头，模板锁定为 <suffix>\n + 原文 + \n</suffix>
    assert "<suffix>\n\nprint(f())\n</suffix>" in sent["messages"][1]["content"]
    assert sent["stream"] is False


@respx.mock
async def test_non_stream_strips_code_fence(client):
    respx.post(f"{BASE}/chat/completions").respond(200, json=chat_body("```python\n    return 1\n```"))
    resp = await client.post("/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s"})
    assert resp.json()["choices"][0]["text"] == "    return 1"


@respx.mock
async def test_non_stream_embedded_tokens(client):
    route = respx.post(f"{BASE}/chat/completions").respond(200, json=chat_body("MID"))
    prompt = "<|fim_prefix|>AAA<|fim_suffix|>BBB<|fim_middle|>"
    resp = await client.post("/v1/completions", json={"model": "fim-default", "prompt": prompt})
    assert resp.status_code == 200
    sent = json.loads(route.calls[0].request.content)
    user = sent["messages"][1]["content"]
    assert "AAA" in user and "BBB" in user


@respx.mock
async def test_echo_prepends_prefix(client):
    respx.post(f"{BASE}/chat/completions").respond(200, json=chat_body("MID"))
    resp = await client.post(
        "/v1/completions", json={"model": "fim-default", "prompt": "PRE", "suffix": "SUF", "echo": True}
    )
    assert resp.json()["choices"][0]["text"] == "PREMID"


@respx.mock
async def test_max_tokens_clamped(client):
    route = respx.post(f"{BASE}/chat/completions").respond(200, json=chat_body("x"))
    await client.post(
        "/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s", "max_tokens": 99999}
    )
    sent = json.loads(route.calls[0].request.content)
    assert sent["max_tokens"] == 128


# ── 错误路径 ──────────────────────────────────────────────
async def test_invalid_json(client):
    resp = await client.post("/v1/completions", content=b"{not json", headers={"Content-Type": "application/json"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_json"


async def test_n_must_be_one(client):
    resp = await client.post("/v1/completions", json={"model": "m", "prompt": "p", "n": 3})
    assert resp.status_code == 400
    assert "n=1" in resp.json()["error"]["message"]


async def test_token_id_prompt_rejected(client):
    resp = await client.post("/v1/completions", json={"model": "m", "prompt": [[1, 2, 3]]})
    assert resp.status_code == 400


@respx.mock
async def test_upstream_500(client):
    respx.post(f"{BASE}/chat/completions").respond(500, json={"error": {"message": "boom"}})
    resp = await client.post("/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s"})
    assert resp.status_code == 502
    body = resp.json()["error"]
    assert body["code"] == "upstream_5xx"
    assert "boom" in body["message"]


@respx.mock
async def test_upstream_429(client):
    respx.post(f"{BASE}/chat/completions").respond(429, json={"error": {"message": "slow down"}})
    resp = await client.post("/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s"})
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "upstream_429"


@respx.mock
async def test_upstream_timeout(client, settings):
    respx.post(f"{BASE}/chat/completions").mock(side_effect=httpx.ConnectTimeout("timeout"))
    resp = await client.post("/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s"})
    assert resp.status_code == 504
    assert resp.json()["error"]["code"] == "upstream_timeout"


@respx.mock
async def test_upstream_non_json(client):
    respx.post(f"{BASE}/chat/completions").respond(200, text="<html>oops</html>")
    resp = await client.post("/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s"})
    assert resp.status_code == 502
    assert resp.json()["error"]["code"] == "upstream_bad_body"


# ── 流式 ──────────────────────────────────────────────────
def sse(*chunks: dict) -> bytes:
    lines = []
    for c in chunks:
        lines.append("data: " + json.dumps(c) + "\n\n")
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def delta(content: str = "", finish: str | None = None) -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "downstream-model",
        "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": finish}],
    }


@respx.mock
async def test_stream_basic(client):
    respx.post(f"{BASE}/chat/completions").respond(
        200,
        content=sse(delta("    return "), delta("a + b"), delta("", "stop")),
        headers={"Content-Type": "text/event-stream"},
    )
    async with client.stream(
        "POST", "/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s", "stream": True}
    ) as resp:
        assert resp.status_code == 200
        raw = ""
        async for chunk in resp.aiter_text():
            raw += chunk

    events = [e for e in raw.split("\n\n") if e.strip()]
    assert events[-1].strip() == "data: [DONE]"
    texts = []
    for e in events[:-1]:
        payload = json.loads(e[len("data: "):])
        texts.append(payload["choices"][0]["text"])
    assert "".join(texts) == "    return a + b"


@respx.mock
async def test_stream_strips_fences_across_chunks(client):
    respx.post(f"{BASE}/chat/completions").respond(
        200,
        content=sse(delta("```python\n"), delta("x = 1"), delta("\n```"), delta("", "stop")),
        headers={"Content-Type": "text/event-stream"},
    )
    async with client.stream(
        "POST", "/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s", "stream": True}
    ) as resp:
        raw = ""
        async for chunk in resp.aiter_text():
            raw += chunk
    texts = []
    for e in [e for e in raw.split("\n\n") if e.strip() and "[DONE]" not in e]:
        texts.append(json.loads(e[len("data: "):])["choices"][0]["text"])
    assert "".join(texts) == "x = 1"


@respx.mock
async def test_stream_usage_emitted_when_requested(client):
    final = delta("", "stop")
    final["usage"] = {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5}
    respx.post(f"{BASE}/chat/completions").respond(
        200, content=sse(delta("hi"), final), headers={"Content-Type": "text/event-stream"}
    )
    async with client.stream(
        "POST",
        "/v1/completions",
        json={
            "model": "fim-default",
            "prompt": "p",
            "suffix": "s",
            "stream": True,
            "stream_options": {"include_usage": True},
        },
    ) as resp:
        raw = ""
        async for chunk in resp.aiter_text():
            raw += chunk

    payloads = [json.loads(e[len("data: "):]) for e in raw.split("\n\n") if e.startswith("data: {")]
    usages = [p.get("usage") for p in payloads if p.get("usage")]
    assert usages and usages[-1]["total_tokens"] == 5


@respx.mock
async def test_stream_upstream_error_as_sse(client):
    respx.post(f"{BASE}/chat/completions").respond(500, json={"error": {"message": "boom"}})
    async with client.stream(
        "POST", "/v1/completions", json={"model": "fim-default", "prompt": "p", "suffix": "s", "stream": True}
    ) as resp:
        raw = ""
        async for chunk in resp.aiter_text():
            raw += chunk
    assert "upstream_error" in raw
    assert "[DONE]" in raw


# ── 其他端点 ──────────────────────────────────────────────
async def test_models(client):
    resp = await client.get("/v1/models")
    assert resp.status_code == 200
    ids = [m["id"] for m in resp.json()["data"]]
    assert "fim-default" in ids


@respx.mock
async def test_health(client):
    respx.get(f"{BASE}/models").respond(200, json={"data": []})
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["upstream"]["reachable"] is True
    # 管理页跨端口轮询依赖这两项：实例标识 + 允许跨源读取
    assert resp.json()["app"] == "fim2chat"
    assert isinstance(resp.json()["started_at"], float)
    assert resp.headers["access-control-allow-origin"] == "*"


async def test_health_probe_is_cheap(client):
    """probe 模式只确认进程活着，不去 ping OpenAI 服务（否则轮询会打爆下游）。"""
    resp = await client.get("/health?probe=1")
    assert resp.status_code == 200
    data = resp.json()
    assert data["app"] == "fim2chat"
    assert data["status"] == "ok"
    assert "upstream" not in data
    assert resp.headers["access-control-allow-origin"] == "*"
