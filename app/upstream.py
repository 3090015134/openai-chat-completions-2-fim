"""OpenAI /chat/completions 服务异步客户端。"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.config import Settings
from app.schemas import ChatCompletionRequest, Usage


class UpstreamError(RuntimeError):
    def __init__(self, message: str, *, status: int = 502, code: str = "upstream_error") -> None:
        self.status = status
        self.code = code
        super().__init__(message)


def _auth_headers(settings: Settings) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    key = settings.upstream.resolved_api_key
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _url(settings: Settings, path: str) -> str:
    return settings.upstream.base_url.rstrip("/") + path


def _timeout(settings: Settings) -> httpx.Timeout:
    return httpx.Timeout(
        settings.upstream.timeout_s,
        connect=settings.upstream.connect_timeout_s,
    )


def _raise_for_upstream(resp: httpx.Response, body: Any) -> None:
    status = resp.status_code
    if 200 <= status < 300:
        return

    message = f"OpenAI 服务返回 HTTP {status}"
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("message"):
            message = str(err["message"])
        elif isinstance(err, str):
            message = err
        elif body.get("message"):
            message = str(body["message"])

    if status == 429:
        raise UpstreamError(message, status=429, code="upstream_429")
    if status in (401, 403):
        raise UpstreamError(message, status=502, code="upstream_auth")
    if status >= 500:
        raise UpstreamError(message, status=502, code="upstream_5xx")
    raise UpstreamError(message, status=502, code="upstream_4xx")


def _parse_usage(raw: Any) -> Usage | None:
    if not isinstance(raw, dict):
        return None
    try:
        return Usage(
            prompt_tokens=int(raw.get("prompt_tokens", 0) or 0),
            completion_tokens=int(raw.get("completion_tokens", 0) or 0),
            total_tokens=int(raw.get("total_tokens", 0) or 0),
        )
    except (TypeError, ValueError):
        return None


class UpstreamClient:
    """一次实例复用一个连接池；随应用生命周期创建/关闭。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = httpx.AsyncClient(timeout=_timeout(settings))

    async def aclose(self) -> None:
        await self._client.aclose()

    # ── 非流式 ────────────────────────────────────────────
    async def complete(self, req: ChatCompletionRequest) -> tuple[str, str | None, Usage | None]:
        """返回 (内容, finish_reason, usage)。"""
        payload = req.model_dump(exclude_none=True, exclude={"stream_options"})
        payload["stream"] = False
        try:
            resp = await self._client.post(
                _url(self.settings, "/chat/completions"),
                json=payload,
                headers=_auth_headers(self.settings),
            )
        except httpx.TimeoutException as exc:
            raise UpstreamError("OpenAI 服务请求超时", status=504, code="upstream_timeout") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"OpenAI 服务连接失败：{exc}", status=502) from exc

        try:
            data = resp.json()
        except ValueError:
            raise UpstreamError("OpenAI 服务返回非 JSON 内容", status=502, code="upstream_bad_body") from None

        _raise_for_upstream(resp, data)

        choices = data.get("choices") or []
        if not choices:
            raise UpstreamError("OpenAI 服务返回空 choices", status=502, code="upstream_empty")

        first = choices[0]
        message = first.get("message") or {}
        content = message.get("content") or ""
        if not isinstance(content, str):
            content = str(content)
        return content, first.get("finish_reason"), _parse_usage(data.get("usage"))

    # ── 流式 ──────────────────────────────────────────────
    async def stream(self, req: ChatCompletionRequest) -> AsyncIterator[tuple[str, str | None, Usage | None]]:
        """逐块产出 (delta 文本, finish_reason, usage)。"""
        payload = req.model_dump(exclude_none=True)
        payload["stream"] = True
        payload.setdefault("stream_options", {"include_usage": True})

        try:
            async with self._client.stream(
                "POST",
                _url(self.settings, "/chat/completions"),
                json=payload,
                headers=_auth_headers(self.settings),
            ) as resp:
                if resp.status_code >= 300:
                    raw = await resp.aread()
                    try:
                        body = json.loads(raw)
                    except ValueError:
                        body = None
                    _raise_for_upstream(resp, body)

                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data = json.loads(data_str)
                    except ValueError:
                        continue

                    usage = _parse_usage(data.get("usage"))
                    choices = data.get("choices") or []
                    if not choices:
                        if usage is not None:
                            yield "", None, usage
                        continue
                    first = choices[0]
                    delta = first.get("delta") or {}
                    piece = delta.get("content")
                    if piece is None:
                        piece = ""
                    yield piece, first.get("finish_reason"), usage
        except httpx.TimeoutException as exc:
            raise UpstreamError("OpenAI 服务流式请求超时", status=504, code="upstream_timeout") from exc
        except httpx.HTTPError as exc:
            raise UpstreamError(f"OpenAI 服务流式连接失败：{exc}", status=502) from exc

    # ── 连通性 ────────────────────────────────────────────
    async def ping(self) -> tuple[bool, float]:
        """探测该服务是否可达（不校验模型是否存在）。"""
        import time

        started = time.perf_counter()
        try:
            resp = await self._client.get(_url(self.settings, "/models"), headers=_auth_headers(self.settings))
            ok = resp.status_code < 500
        except httpx.HTTPError:
            ok = False
        return ok, round((time.perf_counter() - started) * 1000, 1)
