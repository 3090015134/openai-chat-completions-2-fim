"""可选的 FIM 三元组异步采集：asyncio.Queue + 后台协程写 JSONL。"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import Settings

log = logging.getLogger(__name__)


class Collector:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        cfg = settings.collector
        self.enabled = cfg.enabled
        self.path: Path = cfg.resolved_path
        self.rotate_bytes = max(1, cfg.rotate_mb) * 1024 * 1024
        self._queue: asyncio.Queue[dict[str, Any]] | None = None
        self._task: asyncio.Task[None] | None = None
        self.dropped = 0
        self.written = 0

    # ── 生命周期 ──────────────────────────────────────────
    def start(self) -> None:
        if not self.enabled or self._task is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._queue = asyncio.Queue(maxsize=self.settings.collector.queue_max)
        self._task = asyncio.create_task(self._worker(), name="fim-collector")

    async def stop(self) -> None:
        if self._queue is not None:
            # 发出哨兵并等待落盘完成
            try:
                self._queue.put_nowait({"_sentinel": True})
            except asyncio.QueueFull:
                pass
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            self._task = None
        self._queue = None

    # ── 写入 ──────────────────────────────────────────────
    def record(
        self,
        *,
        model: str,
        prefix: str,
        suffix: str,
        middle: str,
        finish_reason: str | None,
        latency_ms: float,
        mode: str,
        token_family: str | None = None,
    ) -> None:
        """非阻塞投递；队列满时丢弃并计数，绝不阻塞补全主链路。"""
        if not self.enabled or self._queue is None:
            return
        item = {
            "id": f"fim-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}",
            "model": model,
            "mode": mode,
            "token_family": token_family,
            "prefix": prefix,
            "suffix": suffix,
            "middle": middle,
            "finish_reason": finish_reason,
            "latency_ms": round(latency_ms, 1),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            self._queue.put_nowait(item)
        except asyncio.QueueFull:
            self.dropped += 1

    # ── 后台协程 ──────────────────────────────────────────
    async def _worker(self) -> None:
        assert self._queue is not None
        buffer: list[str] = []
        buffer_bytes = 0

        while True:
            item = await self._queue.get()
            if item.get("_sentinel"):
                await self._flush(buffer)
                break

            line = json.dumps(item, ensure_ascii=False) + "\n"
            buffer.append(line)
            buffer_bytes += len(line.encode("utf-8"))
            self.written += 1

            if buffer_bytes >= 64 * 1024 or self._queue.empty():
                await self._flush(buffer)
                buffer_bytes = 0

    async def _flush(self, buffer: list[str]) -> None:
        if not buffer:
            return
        payload = "".join(buffer)
        buffer.clear()
        try:
            await asyncio.to_thread(self._append, payload)
        except OSError as exc:  # 磁盘满/权限问题不应影响服务
            log.warning("采集落盘失败：%s", exc)

    def _append(self, payload: str) -> None:
        self._rotate_if_needed()
        with self.path.open("a", encoding="utf-8") as fp:
            fp.write(payload)

    def _rotate_if_needed(self) -> None:
        try:
            if self.path.exists() and self.path.stat().st_size >= self.rotate_bytes:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
                self.path.rename(self.path.with_name(f"{self.path.stem}.{stamp}.jsonl"))
        except OSError as exc:
            log.warning("采集文件轮转失败：%s", exc)

    # ── 统计 ──────────────────────────────────────────────
    def stats(self) -> dict[str, Any]:
        size = 0
        if self.path.exists():
            try:
                size = self.path.stat().st_size
            except OSError:
                size = 0
        return {
            "enabled": self.enabled,
            "path": str(self.path),
            "size_bytes": size,
            "written": self.written,
            "dropped": self.dropped,
            "queued": self._queue.qsize() if self._queue is not None else 0,
        }
