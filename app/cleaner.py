"""OpenAI Chat 回复清洗。

Chat 模型倾向输出解释文字与 Markdown 围栏，必须清洗：
- 非流式：整段处理后返回
- 流式：三段状态机（LEADING_CHECK → STREAMING → TRAILING_FLUSH）
"""

from __future__ import annotations

import re
from typing import Iterable, Iterator

from app.config import CleanerConfig

# ``` 或 ```python 等围栏行
_FENCE_OPEN_RE = re.compile(r"^\s*```[A-Za-z0-9_+.#\-]*[ \t]*\r?\n?")
_FENCE_CLOSE_RE = re.compile(r"\n?```\s*$")
_MIDDLE_TAG_RE = re.compile(r"</?middle>")
_PREFIX_SUFFIX_TAG_RE = re.compile(r"</?(?:prefix|suffix)>")


def _strip_fences(text: str) -> str:
    text = _FENCE_OPEN_RE.sub("", text, count=1)
    text = _FENCE_CLOSE_RE.sub("", text, count=1)
    return text


def _strip_tags(text: str) -> str:
    text = _MIDDLE_TAG_RE.sub("", text)
    text = _PREFIX_SUFFIX_TAG_RE.sub("", text)
    return text


def _overlap_len(a_tail_source: str, b_head: str, limit: int) -> int:
    """a_tail_source 的结尾与 b_head 的开头最长重叠长度。"""
    max_len = min(len(a_tail_source), len(b_head), limit)
    for size in range(max_len, 0, -1):
        if a_tail_source.endswith(b_head[:size]):
            return size
    return 0


def _overlap_len_tail(a: str, b_head_source: str, limit: int) -> int:
    """a 的结尾与 b_head_source 的开头的最长重叠（用于裁掉结尾）。"""
    max_len = min(len(a), len(b_head_source), limit)
    for size in range(max_len, 0, -1):
        if a.endswith(b_head_source[:size]):
            return size
    return 0


def trim_overlap(text: str, prefix: str, suffix: str, limit: int = 64) -> str:
    """消除与上下文的边界重复，避免拼接后出现重复代码行。"""
    if not text:
        return text

    head = _overlap_len(prefix, text, limit)
    if head:
        text = text[head:]

    cut = _overlap_len_tail(text, suffix, limit)
    if cut:
        text = text[: len(text) - cut]

    return text


def clean_text(text: str, *, prefix: str, suffix: str, cfg: CleanerConfig) -> str:
    """非流式清洗：去围栏 → 去标签 → 去边界重叠 → 去尾部围栏残片。"""
    if not text:
        return ""

    if cfg.strip_markdown_fences:
        text = _strip_fences(text)
    text = _strip_tags(text)

    # 处理模型只回一行 ``` 之类未闭合的情况
    if cfg.strip_markdown_fences and text.startswith("```"):
        first_nl = text.find("\n")
        text = text[first_nl + 1:] if first_nl != -1 else ""

    if cfg.overlap_trim:
        text = trim_overlap(text, prefix, suffix, cfg.overlap_max_chars)

    return text


class StreamCleaner:
    """流式三段状态机。

    用法：
        cleaner = StreamCleaner(cfg, prefix=..., suffix=...)
        for piece in cleaner.feed(chunk_text):
            yield piece
        for piece in cleaner.finish():
            yield piece
    """

    def __init__(self, cfg: CleanerConfig, *, prefix: str = "", suffix: str = "") -> None:
        self.cfg = cfg
        self.prefix = prefix
        self.suffix = suffix
        self._buf = ""
        self._started = False
        self._done = False

    # ── 内部 ──────────────────────────────────────────────
    def _leading_resolved(self) -> bool:
        """首部缓冲是否可以判定完成。"""
        if "\n" in self._buf:
            return True
        return len(self._buf) >= self.cfg.leading_buffer_chars

    def _flush_leading(self) -> str:
        """判定完成时，剥离开头的围栏/标签后吐出。」"""
        text = self._buf
        self._buf = ""
        self._started = True

        if self.cfg.strip_markdown_fences:
            text = _FENCE_OPEN_RE.sub("", text, count=1)
        text = _strip_tags(text)
        return text

    def _take_safe(self) -> str:
        """从缓冲区取出可安全下发的部分，保留尾部滑窗。"""
        keep = max(0, self.cfg.tail_window_chars)
        if len(self._buf) <= keep:
            return ""
        emit = self._buf[: len(self._buf) - keep]
        self._buf = self._buf[len(self._buf) - keep:]
        return emit

    # ── 对外 ──────────────────────────────────────────────
    def feed(self, chunk: str) -> Iterator[str]:
        if not chunk or self._done:
            return
        self._buf += chunk

        if not self._started:
            if not self._leading_resolved():
                return
            head = self._flush_leading()
            # 首部可能就是全部内容
            self._buf = head + self._buf
            if not head and not self._buf:
                return

        emit = self._take_safe()
        if emit:
            yield emit

    def finish(self) -> Iterator[str]:
        """收尾：对滑窗做围栏/标签/重叠裁剪，吐出最后一段。"""
        if self._done:
            return
        self._done = True

        tail = self._buf
        self._buf = ""

        if not self._started:
            # 全程都没超过心跳阈值，一次性处理
            tail = clean_text(tail, prefix=self.prefix, suffix=self.suffix, cfg=self.cfg)
            if tail:
                yield tail
            return

        if self.cfg.strip_markdown_fences:
            tail = _FENCE_CLOSE_RE.sub("", tail)
            # 未闭合的尾部 ``` 残片
            if tail.endswith("```"):
                tail = tail[:-3]
        tail = _strip_tags(tail)

        if self.cfg.overlap_trim:
            tail = trim_overlap(tail, "", self.suffix, self.cfg.overlap_max_chars)

        if tail:
            yield tail


def iter_cleaned(chunks: Iterable[str], cfg: CleanerConfig, *, prefix: str, suffix: str) -> Iterator[str]:
    cleaner = StreamCleaner(cfg, prefix=prefix, suffix=suffix)
    for chunk in chunks:
        yield from cleaner.feed(chunk)
    yield from cleaner.finish()
