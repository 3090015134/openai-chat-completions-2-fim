"""FastAPI 应用：/v1/completions（FIM 入口，供 IDE 端调用）→ OpenAI /chat/completions 服务。"""

from __future__ import annotations

import logging
import sys
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse

from app import paths
from app.admin import router as admin_router
from app.cleaner import StreamCleaner, clean_text
from app.config import ConfigError, Settings, load_settings
from app.fim_parser import extract_fim
from app.prompt_builder import map_request, truncate_context
from app.runtime import RingBufferHandler, Runtime
from app.schemas import (
    CompletionChoice,
    CompletionRequest,
    CompletionResponse,
    CompletionStreamChoice,
    CompletionStreamChunk,
    ErrorBody,
    ErrorResponse,
    ModelCard,
    ModelList,
    Usage,
    new_id,
    now_ts,
)
from app.upstream import UpstreamError

log = logging.getLogger("fim2chat")

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

# 管理页改端口后要跨端口轮询 /health，那边必须能读到响应
HEALTH_CORS = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}
# 进程启动时刻：管理页用它区分重启前后的实例，避免跳回还没退出的旧进程
APP_STARTED_AT = time.time()


def error_response(
    status: int, message: str, *, code: str, type_: str = "invalid_request_error"
) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(message=message, type=type_, code=code))
    return JSONResponse(status_code=status, content=body.model_dump())


def setup_logging() -> RingBufferHandler:
    """控制台 + 内存环形缓冲（管理页读）；文件日志交给启动器滚动写。"""
    ring = RingBufferHandler(1000)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    ring.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        if isinstance(h, RingBufferHandler):
            root.removeHandler(h)
    root.addHandler(ring)

    if not any(isinstance(h, logging.StreamHandler) and not isinstance(h, RingBufferHandler) for h in root.handlers):
        stream = logging.StreamHandler(sys.stderr if sys.stderr else sys.stdout)
        stream.setFormatter(formatter)
        root.addHandler(stream)

    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    return ring


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        paths.ensure_dirs()
        cfg = settings or load_settings()
        app.state.settings = cfg
        app.state.runtime = Runtime(cfg)
        await app.state.runtime.start()
        log.info("服务启动：%s:%s → %s", cfg.server.host, cfg.server.port, cfg.upstream.base_url)
        try:
            yield
        finally:
            await app.state.runtime.stop()
            log.info("服务已停止")

    app = FastAPI(title="fim2chat", version="0.1.0", lifespan=lifespan)
    app.state.ring = setup_logging()
    app.include_router(admin_router)

    @app.get("/")
    async def index():
        return RedirectResponse(url="/admin")

    # ── 健康检查 ──────────────────────────────────────────
    @app.get("/health")
    async def health(request: Request, probe: bool = False):
        rt: Runtime = request.app.state.runtime
        if probe:
            # 轮询场景：只回最小信息，不去 ping OpenAI 服务
            return JSONResponse(
                {"app": "fim2chat", "status": "ok", "started_at": APP_STARTED_AT},
                headers=HEALTH_CORS,
            )
        reachable, latency = await rt.upstream.ping()
        return JSONResponse(
            {
                "app": "fim2chat",
                "status": "ok",
                "started_at": APP_STARTED_AT,
                "upstream": {
                    "reachable": reachable,
                    "latency_ms": latency,
                    "base_url": rt.settings.upstream.base_url,
                },
                "collector": rt.collector.stats(),
            },
            headers=HEALTH_CORS,
        )

    # ── 模型列表 ──────────────────────────────────────────
    @app.get("/v1/models", response_model=ModelList)
    async def models(request: Request):
        rt: Runtime = request.app.state.runtime
        ids = rt.settings.model_list() or ["fim-default"]
        return ModelList(data=[ModelCard(id=i) for i in ids])

    # ── FIM 入口 ──────────────────────────────────────────
    @app.post("/v1/completions")
    async def completions(request: Request):
        rt: Runtime = request.app.state.runtime
        cfg = rt.settings
        upstream = rt.upstream
        collector = rt.collector

        try:
            payload = await request.json()
        except ValueError:
            log.warning("请求体不是合法 JSON")
            return error_response(400, "请求体不是合法 JSON", code="invalid_json")

        try:
            req = CompletionRequest(**payload)
            prompt_text = req.prompt_text()
        except ValueError as exc:
            log.warning("请求参数非法：%s", exc)
            return error_response(400, str(exc), code="invalid_request")

        try:
            parsed = extract_fim(prompt=prompt_text, suffix=req.suffix, token_sets=cfg.fim_tokens)
        except ValueError as exc:
            return error_response(400, str(exc), code="fim_parse_error")

        parsed = truncate_context(parsed, cfg)
        model_cfg = cfg.model_for(req.model)
        chat_req = map_request(req, parsed, model_cfg, cfg)

        started = time.perf_counter()
        completion_id = new_id("cmpl-fim2chat")

        if not req.stream:
            try:
                content, finish_reason, usage = await upstream.complete(chat_req)
            except UpstreamError as exc:
                log.warning("OpenAI 服务失败：%s", exc)
                return error_response(exc.status, str(exc), code=exc.code, type_="upstream_error")

            text = clean_text(content, prefix=parsed.prefix, suffix=parsed.suffix, cfg=cfg.cleaner)
            if req.echo:
                text = parsed.prefix + text

            latency_ms = (time.perf_counter() - started) * 1000
            collector.record(
                model=req.model,
                prefix=parsed.prefix,
                suffix=parsed.suffix,
                middle=text,
                finish_reason=finish_reason,
                latency_ms=latency_ms,
                mode=parsed.mode,
                token_family=parsed.token_family,
            )
            log.info(
                "completion model=%s mode=%s prefix=%dch suffix=%dch out=%dch %.0fms",
                req.model,
                parsed.mode,
                len(parsed.prefix),
                len(parsed.suffix),
                len(text),
                latency_ms,
            )
            return JSONResponse(
                CompletionResponse(
                    id=completion_id,
                    model=req.model,
                    choices=[CompletionChoice(text=text, finish_reason=finish_reason or "stop")],
                    usage=usage,
                ).model_dump()
            )

        # ── 流式 ──────────────────────────────────────────
        include_usage = bool(req.stream_options and req.stream_options.include_usage)

        async def event_stream():
            created = now_ts()
            cleaner = StreamCleaner(cfg.cleaner, prefix=parsed.prefix, suffix=parsed.suffix)
            final_reason: str | None = None
            final_usage: Usage | None = None
            collected: list[str] = []

            def emit(text: str, finish: str | None = None, usage: Usage | None = None) -> str:
                chunk = CompletionStreamChunk(
                    id=completion_id,
                    created=created,
                    model=req.model,
                    choices=[CompletionStreamChoice(text=text, finish_reason=finish)],
                    usage=usage,
                )
                return "data: " + chunk.model_dump_json() + "\n\n"

            try:
                if req.echo and parsed.prefix:
                    collected.append(parsed.prefix)
                    yield emit(parsed.prefix)

                async for piece, finish_reason, usage in upstream.stream(chat_req):
                    if usage is not None:
                        final_usage = usage
                    if finish_reason:
                        final_reason = finish_reason
                    if not piece:
                        continue
                    for out in cleaner.feed(piece):
                        if out:
                            collected.append(out)
                            yield emit(out)

                for out in cleaner.finish():
                    if out:
                        collected.append(out)
                        yield emit(out)

                yield emit("", final_reason or "stop", final_usage if include_usage else None)
                yield "data: [DONE]\n\n"

                latency_ms = (time.perf_counter() - started) * 1000
                middle = "".join(collected[len(parsed.prefix):] if req.echo and parsed.prefix else collected)
                collector.record(
                    model=req.model,
                    prefix=parsed.prefix,
                    suffix=parsed.suffix,
                    middle=middle,
                    finish_reason=final_reason or "stop",
                    latency_ms=latency_ms,
                    mode=parsed.mode,
                    token_family=parsed.token_family,
                )
                log.info(
                    "stream model=%s mode=%s out=%dch %.0fms",
                    req.model,
                    parsed.mode,
                    len(middle),
                    latency_ms,
                )
            except UpstreamError as exc:
                log.warning("流式调用 OpenAI 服务失败：%s", exc)
                body = ErrorResponse(error=ErrorBody(message=str(exc), type="upstream_error", code=exc.code))
                yield "data: " + body.model_dump_json() + "\n\n"
                yield "data: [DONE]\n\n"

        return StreamingResponse(event_stream(), media_type="text/event-stream", headers=SSE_HEADERS)

    # ── 异常兜底 ──────────────────────────────────────────
    @app.exception_handler(ConfigError)
    async def _config_error(request: Request, exc: ConfigError):  # pragma: no cover
        return error_response(500, str(exc), code="config_error", type_="server_error")

    return app


app = create_app()
