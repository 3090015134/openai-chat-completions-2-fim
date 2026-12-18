"""可变运行时状态：配置可热重载，服务客户端与采集器随之重建。"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any

from app.collector import Collector
from app.config import Settings
from app.upstream import UpstreamClient

log = logging.getLogger("fim2chat")


class RingBufferHandler(logging.Handler):
    """内存日志环形缓冲，供管理页读取；不进磁盘。"""

    def __init__(self, capacity: int = 1000) -> None:
        super().__init__()
        self._records: deque[dict[str, Any]] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._records.append(
                {
                    "level": record.levelname,
                    "logger": record.name,
                    "message": record.getMessage(),
                    "time": self.formatter.formatTime(record) if self.formatter else "",
                    "ms": int(record.created * 1000),
                }
            )
        except Exception:  # pragma: no cover - 日志本身不能抛
            pass

    def tail(self, limit: int = 200) -> list[dict[str, Any]]:
        items = list(self._records)
        return items[-limit:]


class Runtime:
    """进程内单例，持有当前生效的配置与依赖。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.upstream = UpstreamClient(settings)
        self.collector = Collector(settings)
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        self.collector.start()

    async def stop(self) -> None:
        await self.collector.stop()
        await self.upstream.aclose()

    async def apply_settings(self, new_settings: Settings) -> None:
        """热替换配置：重建服务客户端，采集器按新配置重启。"""
        async with self._lock:
            old_upstream = self.upstream
            old_collector = self.collector

            self.settings = new_settings
            self.upstream = UpstreamClient(new_settings)
            self.collector = Collector(new_settings)

            await old_collector.stop()
            await old_upstream.aclose()
            self.collector.start()
            log.info("配置已热重载：upstream=%s", new_settings.upstream.base_url)

    # ── 状态汇总 ──────────────────────────────────────────
    def status(self) -> dict[str, Any]:
        cfg = self.settings
        return {
            "version": "0.1.0",
            "server": {"host": cfg.server.host, "port": cfg.server.port},
            "upstream": {
                "base_url": cfg.upstream.base_url,
                "has_api_key": bool(cfg.upstream.resolved_api_key),
                "timeout_s": cfg.upstream.timeout_s,
            },
            "models": {name: m.model_dump() for name, m in cfg.models.items()},
            "fim_tokens": [t.model_dump() for t in cfg.fim_tokens],
            "context": cfg.context.model_dump(),
            "cleaner": cfg.cleaner.model_dump(),
            "collector": self.collector.stats(),
            "config_file": str(cfg.config_file) if cfg.config_file else None,
        }
