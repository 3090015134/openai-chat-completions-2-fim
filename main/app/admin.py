"""管理页后端：内置静态页 + 状态/配置/测试/日志/采集开关/生命周期。"""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse

from app import paths
from app.cleaner import clean_text
from app.config import (
    CONFIG_TEMPLATE,
    ConfigError,
    Settings,
    load_yaml_mapping,
    parse_settings,
    patch_yaml_scalar,
)
from app.fim_parser import extract_fim
from app.prompt_builder import map_request, truncate_context
from app.runtime import Runtime
from app.schemas import CompletionRequest, TestCompletionRequest
from app.upstream import UpstreamError

log = logging.getLogger("fim2chat.admin")

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _is_loopback(request: Request) -> bool:
    client = request.client
    host = client.host if client else ""
    return host in {"127.0.0.1", "::1"}


def _host_header_ok(request: Request) -> bool:
    """防 DNS rebinding：Host 头必须是回环名字。"""
    host = request.headers.get("host", "")
    name = host.rsplit(":", 1)[0].strip("[]").lower()
    return name in LOOPBACK_HOSTS


class AdminGuard:
    """/admin/* 一律只允许本机访问，即使服务改绑 0.0.0.0。"""

    async def __call__(self, request: Request) -> None:
        if not (_is_loopback(request) and _host_header_ok(request)):
            from fastapi import HTTPException

            raise HTTPException(status_code=403, detail="管理接口仅允许本机访问")


router = APIRouter(prefix="/admin", dependencies=[])


def _rt(request: Request) -> Runtime:
    return request.app.state.runtime


def _admin_html() -> str:
    path: Path = paths.bundle_dir() / "app" / "web" / "admin.html"
    return path.read_text(encoding="utf-8")


# ── 页面 ────────────────────────────────────────────────────
@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def admin_page(request: Request):
    guard = AdminGuard()
    await guard(request)
    return HTMLResponse(_admin_html())


# ── 状态 ────────────────────────────────────────────────────
@router.get("/api/status")
async def api_status(request: Request):
    await AdminGuard()(request)
    rt = _rt(request)
    reachable, latency = await rt.upstream.ping()
    payload = rt.status()
    payload["upstream"]["reachable"] = reachable
    payload["upstream"]["latency_ms"] = latency
    return payload


# ── 配置读写 ────────────────────────────────────────────────
@router.get("/api/config", response_class=PlainTextResponse)
async def api_config_get(request: Request):
    await AdminGuard()(request)
    rt = _rt(request)
    target = rt.settings.config_file or paths.config_path()
    # 直接回磁盘原文：注释、顺序、缩进全部保留，用户看到的就是真实文件内容。
    try:
        if target.exists():
            text = target.read_text(encoding="utf-8")
            if text.strip():
                return PlainTextResponse(text, media_type="text/yaml; charset=utf-8")
    except OSError as exc:
        log.warning("读取配置文件失败，回退到模板：%s", exc)
    # 文件不存在或为空：首次打开引导页，给带注释的模板供用户编辑
    return PlainTextResponse(CONFIG_TEMPLATE, media_type="text/yaml; charset=utf-8")


@router.put("/api/config")
async def api_config_put(request: Request):
    await AdminGuard()(request)
    rt = _rt(request)
    raw = (await request.body()).decode("utf-8")

    try:
        mapping = load_yaml_mapping(raw)
        new_settings = parse_settings(mapping, config_file=rt.settings.config_file)
    except ConfigError as exc:
        return JSONResponse(
            status_code=400,
            content={
                "error": {"message": str(exc), "type": "config_error", "line": exc.line}
            },
        )

    # apply_settings 会整体替换 rt.settings，先留一份旧监听地址用于对比
    old_server = rt.settings.server.model_copy()

    target = rt.settings.config_file or paths.config_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            backup = target.with_suffix(target.suffix + ".bak")
            backup.write_text(target.read_text(encoding="utf-8"), encoding="utf-8")
        target.write_text(raw, encoding="utf-8")
    except OSError as exc:
        return JSONResponse(
            status_code=500,
            content={
                "error": {"message": f"写入配置文件失败：{exc}", "type": "server_error"}
            },
        )

    await rt.apply_settings(new_settings)

    # 监听地址不能热改：先把响应写回浏览器，再让本进程退出、由新实例按新配置重新监听。
    restart = None
    if new_settings.server != old_server:
        restart = {
            "host": new_settings.server.host,
            "port": new_settings.server.port,
            "old_host": old_server.host,
            "old_port": old_server.port,
            "url": (
                f"http://{browse_host(new_settings.server.host)}"
                f":{new_settings.server.port}/admin"
            ),
        }
        schedule_restart(restart)

    return {
        "ok": True,
        "config_file": str(target),
        "need_restart": restart is not None,
        "restart": restart,
    }


# ── 测试补全 ────────────────────────────────────────────────
@router.post("/api/test-completion")
async def api_test_completion(request: Request):
    await AdminGuard()(request)
    rt = _rt(request)
    try:
        payload = await request.json()
        test = TestCompletionRequest(**payload)
    except ValueError as exc:
        return JSONResponse(
            status_code=400,
            content={"error": {"message": str(exc), "type": "invalid_request"}},
        )

    cfg = rt.settings
    parsed = extract_fim(
        prompt=test.prefix, suffix=test.suffix, token_sets=cfg.fim_tokens
    )
    parsed = truncate_context(parsed, cfg)
    model_cfg = cfg.model_for(test.model)
    req = CompletionRequest(
        model=test.model,
        prompt=test.prefix,
        suffix=test.suffix,
        max_tokens=test.max_tokens,
    )
    chat_req = map_request(req, parsed, model_cfg, cfg)

    started = time.perf_counter()
    try:
        content, finish_reason, usage = await rt.upstream.complete(chat_req)
    except UpstreamError as exc:
        return JSONResponse(
            status_code=exc.status,
            content={
                "error": {
                    "message": str(exc),
                    "type": "upstream_error",
                    "code": exc.code,
                }
            },
        )
    latency_ms = round((time.perf_counter() - started) * 1000, 1)
    text = clean_text(
        content, prefix=parsed.prefix, suffix=parsed.suffix, cfg=cfg.cleaner
    )

    return {
        "ok": True,
        "text": text,
        "raw_text": content,
        "finish_reason": finish_reason,
        "usage": usage.model_dump() if usage else None,
        "latency_ms": latency_ms,
        "mode": parsed.mode,
        "token_family": parsed.token_family,
        "upstream_model": model_cfg.upstream_model,
        "prompt_preview": chat_req.messages[1].content,
    }


# ── 日志 ────────────────────────────────────────────────────
@router.get("/api/logs")
async def api_logs(request: Request, tail: int = 200):
    await AdminGuard()(request)
    handler: Any = request.app.state.ring
    return {"items": handler.tail(max(1, min(tail, 1000)))}


# ── 采集开关 ────────────────────────────────────────────────
@router.get("/api/collector")
async def api_collector_get(request: Request):
    await AdminGuard()(request)
    return _rt(request).collector.stats()


@router.post("/api/collector")
async def api_collector_set(request: Request):
    await AdminGuard()(request)
    rt = _rt(request)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(
            status_code=400, content={"error": {"message": "请求体不是合法 JSON"}}
        )

    if "enabled" in body:
        new_cfg = rt.settings.model_copy(
            update={
                "collector": rt.settings.collector.model_copy(
                    update={"enabled": bool(body["enabled"])}
                )
            }
        )
        target = rt.settings.config_file or paths.config_path()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # 只改这一行，不重新序列化：保住用户写的注释与排版。
            try:
                text = (
                    target.read_text(encoding="utf-8")
                    if target.exists()
                    else CONFIG_TEMPLATE
                )
            except OSError:
                text = CONFIG_TEMPLATE
            try:
                patched = patch_yaml_scalar(
                    text,
                    "collector.enabled",
                    bool(body["enabled"]),
                    append_if_missing=True,
                )
            except (KeyError, OSError):
                # 极端情况（文件不可写/结构怪）：退回模板 + 当前值，至少功能可用
                patched = patch_yaml_scalar(
                    CONFIG_TEMPLATE, "collector.enabled", bool(body["enabled"])
                )
            target.write_text(patched, encoding="utf-8")
        except OSError as exc:
            return JSONResponse(
                status_code=500, content={"error": {"message": f"写配置失败：{exc}"}}
            )
        await rt.apply_settings(new_cfg)
    return rt.collector.stats()


# ── 生命周期 ────────────────────────────────────────────────
@router.post("/api/shutdown")
async def api_shutdown(request: Request):
    await AdminGuard()(request)
    import asyncio

    from app import lifecycle

    log.info("收到管理页停止指令")

    async def _stop():
        await asyncio.sleep(0.15)
        if not lifecycle.request_shutdown():
            log.warning("未找到运行中的 uvicorn server，改用信号退出")
            import signal

            os.kill(os.getpid(), signal.SIGTERM)

    asyncio.create_task(_stop())
    return {"ok": True, "message": "服务正在停止"}


@router.post("/api/restart")
async def api_restart(request: Request):
    await AdminGuard()(request)
    import asyncio

    from app import lifecycle

    log.info("收到管理页重启指令")

    async def _restart():
        await asyncio.sleep(0.15)
        spawn_replacement()
        if not lifecycle.request_shutdown():
            os._exit(0)

    asyncio.create_task(_restart())
    return {"ok": True, "message": "服务正在重启"}


def browse_host(host: str) -> str:
    """0.0.0.0 / :: 不能直接丢给浏览器，回落到回环地址。"""
    return "127.0.0.1" if host in {"", "0.0.0.0", "::", "[::]"} else host


def schedule_restart(info: dict[str, Any], delay_s: float = 0.8) -> None:
    """等到本次响应写回浏览器，再重启到新的监听地址。

    延迟不能省：立刻退出会掉断正在发送的响应，管理页就拿不到跳转目标了。
    新进程带着 ``FIM2CHAT_RESTART_FROM`` 等旧进程退出后接管端口。
    """
    import asyncio

    from app import lifecycle

    async def _run() -> None:
        await asyncio.sleep(delay_s)
        log.info(
            "监听地址变更，自动重启：%s:%s → %s:%s",
            info.get("old_host"),
            info.get("old_port"),
            info.get("host"),
            info.get("port"),
        )
        spawn_replacement()
        if not lifecycle.request_shutdown():
            log.warning("未找到运行中的 uvicorn server，改用信号退出")
            import signal

            os.kill(os.getpid(), signal.SIGTERM)

    asyncio.create_task(_run())


def spawn_replacement() -> None:
    """另起一个等待旧进程退出的新实例（同端口、同配置）。"""
    import subprocess

    env = dict(os.environ)
    env["FIM2CHAT_RESTART_FROM"] = str(os.getpid())
    subprocess.Popen(  # noqa: S603 - 自启动，参数均来自本进程
        restart_argv(),
        cwd=os.getcwd(),
        env=env,
        close_fds=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def restart_argv() -> list[str]:
    """重建启动命令。窗口模式下 sys.executable 就是 exe 自身。"""
    if paths.is_frozen():
        return [sys.executable, *sys.argv[1:]]
    module = _module_name()
    if module:
        return [sys.executable, "-m", module, *sys.argv[1:]]
    return [sys.executable, *sys.argv[1:]]


def _module_name() -> str | None:
    """`python -m app.launcher` 启动时能还原出模块名。"""
    import __main__

    spec = getattr(__main__, "__spec__", None)
    return spec.name if spec is not None else None
