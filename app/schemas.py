"""OpenAI 兼容的请求/响应模型（只覆盖本服务用到的字段，多余字段忽略）。"""

from __future__ import annotations

import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:20]}"


def now_ts() -> int:
    return int(time.time())


class StreamOptions(BaseModel):
    include_usage: bool = False


class CompletionRequest(BaseModel):
    """POST /v1/completions 请求体。"""

    model_config = ConfigDict(extra="allow")

    model: str
    prompt: str | list[str] | list[int] | list[list[int]] | None = None
    suffix: str | None = None
    max_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    stop: str | list[str] | None = None
    stream: bool = False
    stream_options: StreamOptions | None = None
    echo: bool = False
    n: int = 1
    best_of: int | None = None
    logprobs: int | None = None

    @field_validator("n")
    @classmethod
    def _only_single(cls, v: int) -> int:
        if v != 1:
            raise ValueError("仅支持 n=1（OpenAI /chat/completions 服务为 Chat 接口，多候选语义不一致）")
        return v

    def prompt_text(self, mode: Literal["first", "join"] = "first") -> str:
        """把 prompt 归一到字符串。"""
        p = self.prompt
        if p is None:
            return ""
        if isinstance(p, str):
            return p
        if isinstance(p, list):
            parts: list[str] = []
            for item in p:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, list):
                    # token id 序列：本服务不做 tokenizer 还原，直接拒绝式忽略
                    raise ValueError("不支持 token-id 形式的 prompt，请传字符串")
                else:
                    parts.append(str(item))
            return parts[0] if mode == "first" and parts else "".join(parts)
        raise ValueError("prompt 类型不支持")


class ParsedFim(BaseModel):
    """FIM 入参拆解结果。"""

    prefix: str
    suffix: str
    mode: Literal["explicit_suffix", "embedded_tokens", "continuation"] = "continuation"
    token_family: str | None = None
    truncated_prefix: bool = False
    truncated_suffix: bool = False


class Usage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class CompletionChoice(BaseModel):
    text: str
    index: int = 0
    logprobs: Any | None = None
    finish_reason: str | None = None


class CompletionResponse(BaseModel):
    id: str = Field(default_factory=lambda: new_id("cmpl-fim2chat"))
    object: Literal["text_completion"] = "text_completion"
    created: int = Field(default_factory=now_ts)
    model: str
    choices: list[CompletionChoice]
    usage: Usage | None = None


class CompletionStreamChoice(BaseModel):
    text: str
    index: int = 0
    logprobs: Any | None = None
    finish_reason: str | None = None


class CompletionStreamChunk(BaseModel):
    id: str
    object: Literal["text_completion"] = "text_completion"
    created: int
    model: str
    choices: list[CompletionStreamChoice]
    usage: Usage | None = None


class ModelCard(BaseModel):
    id: str
    object: Literal["model"] = "model"
    created: int = Field(default_factory=now_ts)
    owned_by: str = "fim2chat"


class ModelList(BaseModel):
    object: Literal["list"] = "list"
    data: list[ModelCard]


class ErrorBody(BaseModel):
    message: str
    type: str = "invalid_request_error"
    param: str | None = None
    code: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody


class ChatMessage(BaseModel):
    role: Literal["system", "user", "assistant"] = "user"
    content: str


class ChatCompletionRequest(BaseModel):
    """发往 OpenAI /chat/completions 服务的请求体。"""

    model: str
    messages: list[ChatMessage]
    temperature: float | None = None
    top_p: float | None = None
    max_tokens: int | None = None
    stop: list[str] | None = None
    stream: bool = False
    stream_options: StreamOptions | None = None


class TestCompletionRequest(BaseModel):
    """管理页「测试补全」入参。"""

    model: str = "fim-default"
    prefix: str = ""
    suffix: str = ""
    max_tokens: int | None = None
